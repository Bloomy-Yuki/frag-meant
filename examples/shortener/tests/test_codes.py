# frag:a0151766
from shortener.codes import decode_id, encode_id, is_valid_url, make_code


# frag:9e39e8fe
def test_roundtrip():
    for n in (0, 1, 61, 62, 12345):
        assert decode_id(encode_id(n)) == n


# frag:22e32c3a
def test_make_code_length():
    assert len(make_code()) == 6


# frag:443c83bc
def test_valid_urls():
    is_valid_url("https://example.com")
    is_valid_url("ftp://example.com")
