"""Embed offline Metal libraries into converted Unity 2022.3 graphics programs."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import hashlib
from pathlib import Path
import struct
import subprocess
import tempfile

import lz4.block
from convert_metal import ROOT, build_code_entry, decompress_blob, parse_blob, parse_code_entry, serialize_blob

BINARY = 0x100
FLAGS = 36
OPTIONS = ('-std=macos-metal2.3', '-mmacosx-version-min=11.0', '-Wno-unused-variable')


@lru_cache(maxsize=1)
def compiler():
    return subprocess.check_output(['xcrun', '-f', 'metal'], text=True).strip()


@lru_cache(maxsize=1)
def fingerprint():
    version = subprocess.check_output([compiler(), '--version'])
    return hashlib.sha256(version + repr(OPTIONS).encode() + Path(__file__).read_bytes()).hexdigest()


def validate(library):
    if (len(library) < 88 or library[:4] != b'MTLB' or
            struct.unpack_from('<Q', library, 16)[0] != len(library) or
            b'NAME\x0c\0xlatMtlMain\0' not in library):
        raise ValueError('Invalid Metal library or missing xlatMtlMain')


def compile_program(source):
    cache = ROOT / 'runtime' / 'metallibs' / fingerprint()
    cache.mkdir(exist_ok=True, parents=True)
    target = cache / (hashlib.sha256(source).hexdigest() + '.metallib')
    if target.exists():
        data = target.read_bytes()
        validate(data)
        return data
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        output = Path(tmp) / 'program.metallib'
        result = subprocess.run([compiler(), *OPTIONS, '-x', 'metal', '-', '-o', output],
                                input=source, capture_output=True)
        if result.returncode:
            raise ValueError(f'{target.stem}: {result.stderr.decode(errors="replace")}')
        data = output.read_bytes()
        validate(data)
        output.replace(target)
        return data


def unpack(payload):
    magic, name, version, offset = struct.unpack_from('<4I', payload)
    if (magic, name, offset) != (0xF00DCAFE, 48, 60) or version not in (5, 6) or payload[name:offset] != b'xlatMtlMain\0':
        raise ValueError('Unexpected Unity Metal program header')
    flags, = struct.unpack_from('<I', payload, FLAGS)
    if flags & BINARY:
        validate(payload[offset:])
        return None
    if flags not in (0x25, 0x27):
        raise ValueError(f'Unexpected Metal compiler flags {flags:#x}')
    return payload[offset:].rstrip(b'\0 \n\r\t') + b'\n'


def replace_program(program, library):
    # Unity passes the exact payload length minus the header to Metal. The
    # vertex channel table then starts at the next four-byte boundary.
    payload = program['payload']
    header = bytearray(payload[:60])
    flags, = struct.unpack_from('<I', header, FLAGS)
    struct.pack_into('<I', header, FLAGS, flags | BINARY)
    tail = program['trailing'][(-len(payload)) % 4:]
    if len(tail) % 4:
        raise ValueError('Misaligned Unity channel table')
    return build_code_entry(program['type'], program['stats'], program['keywords'],
                            bytes(header) + library, bytes(-len(library) % 4) + tail)


def precompile(tree):
    # Built-in resources have an additional OpenGL blob after Metal.
    if tree['platforms'] not in ([14], [14, 15]) or tree['offsets'][0] != [0]:
        raise ValueError('Expected one Metal segment at offset zero')
    entries = parse_blob(decompress_blob(tree, 0))
    pending = {}
    for index, entry in enumerate(entries):
        if entry['type'] not in (23, 24):
            continue
        program = parse_code_entry(entry['raw'])
        source = unpack(program['payload'])
        if source is not None:
            pending.setdefault(source, []).append((index, program))
    if not pending:
        return tree
    with ThreadPoolExecutor(max_workers=8) as pool:
        for programs, library in zip(pending.values(), pool.map(compile_program, pending)):
            for index, program in programs:
                entries[index]['raw'] = replace_program(program, library)
    blob = serialize_blob(entries)
    packed = lz4.block.compress(blob, mode='high_compression', compression=4, store_size=False)
    end = tree['compressedLengths'][0][0]
    extra = bytes(tree['compressedBlob'])[end:]
    offsets = [[0]] + [[offset - end + len(packed) for offset in row] for row in tree['offsets'][1:]]
    return dict(tree, compressedBlob=packed + extra, offsets=offsets,
                compressedLengths=[[len(packed)]] + tree['compressedLengths'][1:],
                decompressedLengths=[[len(blob)]] + tree['decompressedLengths'][1:])
