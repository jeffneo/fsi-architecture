"""Aeron data frames (the term-buffer layout an Aeron Archive recording segment stores), standard library only.

Each frame: a 32-byte little-endian data header, then the payload, padded to the 32-byte frame alignment.
  int32 frameLength (header + payload, unpadded) | uint8 version | uint8 flags | uint16 type | int32 termOffset |
  int32 sessionId | int32 streamId | int32 termId | int64 reservedValue
type 1 is DATA, 0 is PAD; flags 0xC0 marks an unfragmented message (BEGIN and END). The stream position of a frame
is (termId - initialTermId) * termLength + termOffset; this reader handles one term (initialTermId is the first
frame's termId), which is what the fixtures and the live check use.
"""

from __future__ import annotations

import struct

HEADER = struct.Struct("<iBBHiiiiq")
ALIGN = 32
DATA, PAD = 1, 0
UNFRAGMENTED = 0xC0


def align(n: int) -> int:
    return (n + ALIGN - 1) & ~(ALIGN - 1)


def write_frame(payload: bytes, term_offset: int, session_id: int, stream_id: int, term_id: int,
                reserved: int = 0) -> bytes:
    length = HEADER.size + len(payload)
    head = HEADER.pack(length, 0, UNFRAGMENTED, DATA, term_offset, session_id, stream_id, term_id, reserved)
    return (head + payload).ljust(align(length), b"\x00")


class FrameError(ValueError):
    pass


def read_frames(raw: bytes) -> tuple[list[dict], list[dict]]:
    """Frames in file order → (data frames with position and payload, position gaps). A gap is a jump in term
    offset between consecutive frames: frames the recording or the subscriber never saw."""
    frames, gaps = [], []
    at, expected, first_term = 0, None, None
    while at + HEADER.size <= len(raw):
        length, _version, flags, ftype, offset, session, stream, term, _reserved = HEADER.unpack_from(raw, at)
        if length == 0:
            break  # end of the written part of the term
        if length < HEADER.size or at + length > len(raw):
            raise FrameError(f"frame at byte {at}: bad frameLength {length}")
        if first_term is None:
            first_term = term
        if term != first_term:
            raise FrameError(f"frame at byte {at}: term {term} != {first_term}; one term per file")
        if expected is not None and offset != expected:
            gaps.append({"fromPosition": expected, "toPosition": offset, "bytes": offset - expected})
        if ftype == DATA:
            if flags & UNFRAGMENTED != UNFRAGMENTED:
                raise FrameError(f"frame at position {offset}: fragmented messages are not supported")
            frames.append({"streamId": stream, "sessionId": session, "position": offset,
                           "frameLength": length, "payload": raw[at + HEADER.size: at + length]})
        expected = offset + align(length)
        at += align(length)
    return frames, gaps
