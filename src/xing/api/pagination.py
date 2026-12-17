"""Compatibility re-export; pagination primitives belong to the core layer."""

from xing.core.pagination import decode_cursor, encode_cursor

__all__ = ["decode_cursor", "encode_cursor"]
