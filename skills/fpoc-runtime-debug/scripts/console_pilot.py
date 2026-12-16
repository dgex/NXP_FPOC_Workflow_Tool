"""Program an explicitly selected SDK console pilot and verify fresh UART output."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import secrets
import subprocess
import sys
import time

TARGETS = {'frdmmcxn947': ('mcxn947vdf', 0), 'evkbmimxrt1170': ('mimxrt1170_cm7', 0x30000000)}


def check_image(board, image):
    from elftools.elf.elffile import ELFFile
    marker = f'FPOC {board} hello world.'.encode()
    start = TARGETS[board][1]
    with image.open('rb') as stream:
        elf = ELFFile(stream)
        segments = [s for s in elf.iter_segments() if s['p_type'] == 'PT_LOAD' and s['p_filesz']]
        if (not segments or min(s['p_paddr'] for s in segments) != start or
                any(s['p_paddr'] + s['p_filesz'] > start + 0x200000 for s in segments) or
                not any(marker in s.data() for s in segments)):
            raise ValueError('Expected board-specific console image and flash addresses')
    return marker


def exchange(port, marker, timeout=10):
    challenge = secrets.token_hex(8).encode()
    data = bytearray()
    for expected in (marker, challenge):
        if expected == challenge:
            port.write(challenge)
        end = time.monotonic() + (timeout if expected == marker else 10)
        while expected not in data:
            if time.monotonic() >= end or len(data) > 65536:
                raise ValueError('UART response missing: ' + repr(bytes(data[-200:])))
            data.extend(port.read(256))
    return data.decode('utf-8', errors='replace')


def pilot(args):
    import serial
    from serial.tools.list_ports import comports
    marker = check_image(args.board, args.image)
    ports = [p for p in comports() if p.serial_number == args.uid and p.vid == 0x1fc9]
    if len(ports) != 1:
        raise ValueError('Expected one NXP UART matching the full probe serial number')
    target, _ = TARGETS[args.board]
    cmd = [sys.executable, '-m', 'pyocd', 'load', '-u', args.uid, '-t', target,
           '-e', 'sector', '-O', 'auto_unlock=false', '-f', '1000000']
    if args.flash and args.board == 'frdmmcxn947':
        if not args.pack:
            raise ValueError('Provide the NXP MCXN947 device family pack')
        cmd.extend(['--pack', str(args.pack)])
    if args.output.exists():
        raise ValueError('Choose a new evidence file')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with serial.Serial(ports[0].device, 115200, timeout=0.2) as port:
        port.reset_input_buffer()
        if args.capture_only:
            print('Press RESET now. Listening for 90 seconds.', flush=True)
        elif args.board == 'evkbmimxrt1170':
            import rt1170_pilot
            if not args.sdk:
                raise ValueError('Provide the SDK root containing devices/')
            rt1170_pilot.program(args.uid, args.sdk, args.image, args.output.with_suffix('.backup.bin'), port)
        else:
            subprocess.run([*cmd, str(args.image)], check=True, timeout=120)
        uart = exchange(port, marker, timeout=90)
    result = dict(board=args.board, sha256=sha256(args.image.read_bytes()).hexdigest(),
                  captured_utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), uart=uart)
    with args.output.open('x', encoding='utf-8') as f:
        json.dump(result, f, indent=2)
    print(json.dumps(result))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('board', choices=TARGETS)
    parser.add_argument('--image', type=Path, required=True)
    parser.add_argument('--uid', required=True, help='Full serial of the confirmed MCU-Link')
    parser.add_argument('--sdk', type=Path)
    parser.add_argument('--pack', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--capture-only', action='store_true', help='Listen for a physical reset without flashing')
    action.add_argument('--flash', action='store_true',
                        help='Authorize overwriting the selected application')
    try:
        pilot(parser.parse_args())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
