"""RT1170 EVKB M7 pilot adapter for the SDK 64 MiB QuadSPI flash layout."""
import io
import os
from pathlib import Path
import subprocess
import tempfile
import time

BASE = 0x30000000
OFFSET = 0x400
SECTOR = 4096
CAPACITY = 64 * 1024 * 1024


def check_image(data):
    if not (
        8192 < len(data) < 256 * 1024
        and data[:4] == b"FCFB"
        and int.from_bytes(data[0x50:0x54], "little") == CAPACITY
        and data[0xC00:0xC04] == bytes.fromhex("d1002041")
        and int.from_bytes(data[0xC14:0xC18], "little") == BASE + 4096
    ):
        raise ValueError("Unexpected image size, FlexSPI configuration or vector table")


def read(target, addr, length):
    # Limit each read to avoid WAIT responses on long MCU-Link transfers.
    return b"".join(
        bytes(target.read_memory_block8(addr + i, min(128, length - i)))
        for i in range(0, length, 128)
    )


def open_session(uid, sdk):
    from pyocd.core.helpers import ConnectHelper
    from pyocd.core.memory_map import FlashRegion, MemoryMap, RamRegion
    from pyocd.coresight.coresight_target import CoreSightTarget
    from pyocd.coresight.cortex_m import CortexM
    from pyocd.target import TARGET
    from pyocd.target.pack.flash_algo import PackFlashAlgo

    flm = Path(sdk, "devices/RT/RT1170/MIMXRT1176/arm/MIMXRT117x_64MB_QuadSPI_4KB_SEC.FLM")
    ram = RamRegion(start=0x20200000, length=0x20000)
    pack = PackFlashAlgo(str(flm))
    algo = pack.get_pyocd_flash_algo(256, ram)

    class Evkb(CoreSightTarget):
        def __init__(self, session):
            flash = FlashRegion(
                name="flexspi",
                start=BASE,
                length=CAPACITY,
                blocksize=SECTOR,
                page_size=256,
                algo=algo,
                is_boot_memory=True,
            )
            super().__init__(session, MemoryMap(ram, flash))

        def create_init_sequence(self):
            seq = super().create_init_sequence()
            seq.wrap_task(
                "discovery",
                lambda sub: (
                    sub.replace_task("find_aps", self.only_m7)
                    .replace_task("find_components", lambda: None)
                    .replace_task("create_cores", self.m7_core)
                    .replace_task("create_components", lambda: None)
                ),
            )
            return seq

        def m7_core(self):
            # Only the known M7 AP is needed. The ROM table can be clock gated.
            ap = self.aps[0]
            m7 = CortexM(self.session, ap, self.memory_map, 0)
            ap.core = m7
            m7.init()
            self.add_core(m7)

        def only_m7(self):
            self.dp.valid_aps = [0]

    TARGET["evkb1170"] = Evkb
    session = ConnectHelper.session_with_chosen_probe(
        unique_id=uid,
        blocking=False,
        target_override="evkb1170",
        frequency=500000,
        options={
            "auto_unlock": False,
            "connect_mode": "attach",
            "cache.enable_memory": False,
            "reset_type": "hardware",
            "no_config": True,
        },
    )
    if session is None or session.probe.unique_id != uid:
        raise ValueError("Expected exact MCU-Link serial. Check probe permissions")
    return session


def program(uid, sdk, image, backup, port):
    from pyocd.flash.file_programmer import FileProgrammer

    with tempfile.TemporaryDirectory() as temp:
        binary = Path(temp) / 'console.bin'
        subprocess.run(['arm-none-eabi-objcopy', '-O', 'binary', image, binary], check=True)
        data = binary.read_bytes()
    check_image(data)
    with open_session(uid, sdk) as session:
        target = session.target
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if target.read32(0xE000ED00) == 0x411FC272 and target.read32(0x40C84800) == 0x1170B0:
                target.halt()
                time.sleep(0.02)
                if target.is_halted() and target.read32(0x40C84800) == 0x1170B0:
                    break
        else:
            raise ValueError('Could not confirm an awake RT1170 B M7')
        target.halt()
        span = ((OFFSET + len(data) + SECTOR - 1) // SECTOR) * SECTOR
        previous = read(target, BASE, span)
        if backup.exists():
            saved = backup.read_bytes()
            # Resume only an interrupted first-sector erase with every other byte intact.
            if previous != b'\xff' * SECTOR + saved[SECTOR:]:
                raise ValueError('Existing backup does not match interrupted erase')
            previous = saved
        if (len(previous) != span or previous[OFFSET:OFFSET+4] != b'FCFB'
                or int.from_bytes(previous[0x450:0x454], 'little') != CAPACITY):
            raise ValueError('Unexpected existing flash configuration')
        if not backup.exists():
            with backup.open('xb') as stream:
                os.chmod(backup, 0o600)
                stream.write(previous)
        if backup.read_bytes() != previous:
            raise ValueError('Backup verification failed')
        FileProgrammer(session, chip_erase='sector', smart_flash=False, keep_unwritten=True,
                       trust_crc=False).program(io.BytesIO(data), file_format='bin', base_address=BASE+OFFSET)
        target.halt()
        if read(target, BASE+OFFSET, len(data)) != data:
            raise ValueError('Flash readback differs from binary')
        print('Verified bytes:', len(data), flush=True)
        port.reset_input_buffer()
    print('Press RESET on the RT1170 EVKB now. Listening for 90 seconds.', flush=True)
