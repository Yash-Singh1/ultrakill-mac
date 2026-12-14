import struct
import unittest
from unittest.mock import patch
import lz4.block

import metal_library as ml
from convert_metal import converter, build_code_entry, parse_code_entry, serialize_blob, parse_blob, decompress_blob


class MetalLibraries(unittest.TestCase):
    def setUp(self):
        self.payload = converter.build_metal_payload('vertex float4 xlatMtlMain() { return 0; }', 2)
        self.channels = struct.pack('<4I', 1, 1, 0, 13)
        self.raw = build_code_entry(23, (1, 2, 3, 4), ['FOG_LINEAR'], self.payload,
                                    b'\0\0' + self.channels)

    def test_binary_alignment_and_bindings(self):
        for remainder in range(4):
            program = parse_code_entry(self.raw)
            data = bytes(100 + remainder)
            rebuilt = parse_code_entry(ml.replace_program(program, data))
            self.assertEqual(rebuilt['payload'][60:], data)
            self.assertEqual(rebuilt['payload'][48:60], b'xlatMtlMain\0')
            self.assertEqual(struct.unpack_from('<I', rebuilt['payload'], 36)[0], 0x125)
            self.assertEqual(rebuilt['trailing'], bytes(-remainder % 4) + self.channels)
            for field in ('keywords', 'stats', 'type'):
                self.assertEqual(rebuilt[field], program[field])

    def test_duplicate_variants_and_parameter_blob(self):
        param = struct.pack('<II', 0, 7)
        raw = serialize_blob([dict(raw=x, seg=0) for x in (self.raw, param, self.raw)])
        compressed = lz4.block.compress(raw, store_size=False)
        d = dict(platforms=[14], offsets=[[0]], compressedBlob=compressed,
                 compressedLengths=[[len(compressed)]], decompressedLengths=[[len(raw)]])
        with patch.object(ml, 'compile_program', wraps=ml.compile_program) as build:
            result = ml.precompile(d)
            self.assertIs(ml.precompile(result), result)
            build.assert_called_once()
        entries = parse_blob(decompress_blob(result, 0))
        self.assertEqual(entries[0], entries[2])
        self.assertEqual(entries[1]['raw'], param)
        self.assertEqual(decompress_blob(d, 0), raw)
        library = parse_code_entry(entries[0]['raw'])['payload'][60:]
        ml.validate(library)
        with self.assertRaises(ValueError):
            ml.validate(library[:-1])

    def test_unity_default_resources_keep_the_other_platform(self):
        payload = bytearray(self.payload)
        struct.pack_into('<I', payload, 8, 5)
        struct.pack_into('<I', payload, 36, 0x27)
        code = build_code_entry(23, (0, 0, 0, 0), [], bytes(payload), b'\0\0' + self.channels)
        raw = serialize_blob([dict(raw=code, seg=0)])
        first = lz4.block.compress(raw, store_size=False)
        other = b'opaque data'
        tree = dict(platforms=[14, 15], offsets=[[0], [len(first)]], compressedBlob=first + other,
                    compressedLengths=[[len(first)], [len(other)]],
                    decompressedLengths=[[len(raw)], [len(other)]])
        result = ml.precompile(tree)
        self.assertEqual(decompress_blob(result, 1), other)
        program = parse_code_entry(parse_blob(decompress_blob(result, 0))[0]['raw'])
        self.assertEqual(struct.unpack_from('<I', program['payload'], 36)[0], 0x127)
        self.assertIsNone(ml.unpack(program['payload']))

    def test_unknown_flags_fail_closed(self):
        payload = bytearray(self.payload)
        payload[36] |= 0x80
        with self.assertRaises(ValueError):
            ml.unpack(payload)


if __name__ == '__main__':
    unittest.main()
