"""Shared schema and requirement coverage checks."""
import json
from pathlib import Path
from jsonschema import Draft7Validator

REF = Path(__file__).resolve().parents[1] / 'references'


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def coverage(rows, expected=None):
    ids = [row['id'] for row in rows]
    require(len(set(ids)) == len(ids), 'Duplicate feature ID')
    if expected is not None:
        require(set(ids) == {row['id'] for row in expected},
                'Feature IDs must exactly cover all configured requirements')


def validate(data, name):
    folder = REF.parents[1] / 'fpoc-application-planner/references' if name == 'application_plan' else REF
    schema = read(folder / (name + '.schema.json'))
    for error in Draft7Validator(schema).iter_errors(data):
        raise ValueError(f'{name} {error.json_path}: {error.message}')
    if name == 'fpoc_config':
        coverage(data['features'])
        require(data['project']['demo_name'].lower() not in ('analysis', 'debug'),
                'Reserved project directory')
    return data


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('name', choices=['application_plan'] + [p.name.split('.')[0] for p in REF.glob('*.schema.json')])
    parser.add_argument('file')
    args = parser.parse_args()
    try:
        validate(read(args.file), args.name)
    except (OSError, ValueError) as e:
        parser.error(str(e))
