from o2sync.protocol import Reassembler, build_frame, crc8


def test_reference_frames():
    # published by ecostech/viatom-ble, and the INFO frame we sent to a real Checkme O2 Max
    assert build_frame(0x17).hex() == "aa17e8000000001b"
    assert build_frame(0x14).hex() == "aa14eb00000000c6"


def test_crc_table_start():
    assert [crc8(bytes([i])) for i in range(5)] == [0x00, 0x07, 0x0E, 0x09, 0x1C]


def test_reassembly_fragmented_with_noise():
    f1 = build_frame(0x00, 3, b"hello world" * 10, header=0x55)
    f2 = build_frame(0x00, 4, b"", header=0x55)
    stream = b"\x01\x55\x00" + f1 + f2  # leading garbage incl. a fake header byte
    r = Reassembler()
    got = []
    for i in range(0, len(stream), 7):
        got += r.feed(stream[i:i + 7])
    assert [(g.block, g.payload) for g in got] == [(3, b"hello world" * 10), (4, b"")]
    assert r.dropped_bytes == 3


def test_reassembly_rejects_bad_crc_then_resyncs():
    good = build_frame(0x00, 1, b"abc", header=0x55)
    bad = bytearray(good)
    bad[-1] ^= 0xFF
    got = Reassembler().feed(bytes(bad) + good)
    assert len(got) == 1 and got[0].payload == b"abc"


def test_error_status_is_surfaced():
    got = Reassembler().feed(build_frame(0x09, 0, b"", header=0x55))
    assert got[0].status == 9 and not got[0].ok
