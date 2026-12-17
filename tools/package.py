"""Build a deterministic offline distribution from the project allowlist."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from install import SKILLS, SOURCE, inventory

VERSION = '1.0.1-rc.1'
NAME = 'NXP_FPOC_Workflow_Tool'
SBOM = 'SBOM-fpoc.spdx.json'
UPSTREAM = 'SBOM-board-migrator.spdx.json'


def files():
    paths = [ROOT / name for name in ('README.md', 'LICENSE.txt', 'LICENSE_ADDENDUM.txt',
                                       'install.py', 'INSTALL.md', UPSTREAM)]
    paths.extend(ROOT / 'docs' / name for name in (
        'ARCHITECTURE.md', 'JOURNAL_AND_MEMORY.md', 'getting_started.md',
        'hardware_pilot.md', 'installation_guide.md',
    ))
    for name in SKILLS:
        paths.extend(inventory(SOURCE / name).values())
    for path in sorted(paths):
        if path.is_symlink() or ROOT not in path.resolve().parents:
            raise ValueError(f'Unexpected package path {path}')
        yield path.relative_to(ROOT).as_posix(), path.read_bytes()


def sbom(payload):
    doc = json.loads(payload[UPSTREAM])
    upstream = doc['packages'][0]
    package_id = 'SPDXRef-FPOC'
    digest = hashlib.sha256(json.dumps([(n, hashlib.sha256(b).hexdigest())
                                      for n, b in payload.items()]).encode()).hexdigest()
    doc.update(name=NAME, documentNamespace=f'https://github.com/dgex/{NAME}/spdx/{digest}',
               creationInfo=dict(created='2026-12-16T00:00:00Z', creators=['Tool: FPOC-package-' + VERSION]))
    doc['packages'].append(dict(SPDXID=package_id, name=NAME, versionInfo=VERSION,
                                downloadLocation='NOASSERTION', filesAnalyzed=False,
                                licenseDeclared=upstream['licenseDeclared'], licenseConcluded='NOASSERTION',
                                copyrightText='NOASSERTION', comment='Includes LICENSE_ADDENDUM.txt'))
    doc['relationships'] = [dict(spdxElementId=doc['SPDXID'], relationshipType='DESCRIBES',
                                 relatedSpdxElement=package_id),
                            dict(spdxElementId=package_id, relationshipType='GENERATED_FROM',
                                 relatedSpdxElement=upstream['SPDXID'])]
    for dependency in ['jsonschema', 'pypdf', 'openpyxl', 'pyserial', 'pyocd', 'pyelftools', 'cmake', 'ninja']:
        ref = 'SPDXRef-' + dependency
        doc['packages'].append(dict(SPDXID=ref, name=dependency, downloadLocation='NOASSERTION',
                                    filesAnalyzed=False, licenseConcluded='NOASSERTION',
                                    licenseDeclared='NOASSERTION', copyrightText='NOASSERTION',
                                    comment='External Python dependency, not bundled'))
        doc['relationships'].append(dict(spdxElementId=package_id, relationshipType='DEPENDS_ON',
                                         relatedSpdxElement=ref))
    return (json.dumps(doc, indent=2) + '\n').encode()


def checksum(name, data):
    return f'{hashlib.sha256(data).hexdigest()}  {name}\n'


def package(dest):
    payload = dict(files())
    payload[SBOM] = sbom(payload)
    payload['SHA256SUMS'] = ''.join(checksum(n, b) for n, b in payload.items()).encode()
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / f'{NAME}-{VERSION}.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        for name, content in payload.items():
            info = zipfile.ZipInfo(f'{archive.stem}/{name}', (2026, 12, 16, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, content, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    (dest / (archive.name + '.sha256')).write_text(checksum(archive.name, archive.read_bytes()), encoding='ascii')
    return archive


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT / 'dist')
    print(package(parser.parse_args().out))
