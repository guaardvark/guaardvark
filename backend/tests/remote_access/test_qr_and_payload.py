from urllib.parse import parse_qs, urlsplit

import pytest

from gvremote import pairing, qr


def test_payload_carries_code_name_and_addresses():
    text = pairing.payload("abc-DEF_123", "Kim's box", ["https://10.42.0.1:8211", "https://192.168.1.5:8211"],
                           "https://box.tail1234.ts.net", "Zm9v_YmFy-fingerprint")
    parts = urlsplit(text)
    q = parse_qs(parts.query)
    assert (parts.scheme, parts.netloc) == ("guaardvark", "pair")
    assert q == {"v": ["2"], "c": ["abc-DEF_123"], "n": ["Kim's box"], "f": ["Zm9v_YmFy-fingerprint"],
                 "l": ["https://10.42.0.1:8211", "https://192.168.1.5:8211"], "r": ["https://box.tail1234.ts.net"]}


def test_payload_without_tailscale_has_no_remote():
    assert "&r=" not in pairing.payload("c", "box", ["https://10.42.0.1:8211"], None, "fp")


def test_payload_through_tailscale_alone_has_no_fingerprint():
    text = pairing.payload("c", "box", [], "https://box.tail1234.ts.net", "fp")
    assert "&f=" not in text and "&l=" not in text


def test_matrix_shape_and_finder_patterns():
    m = qr.matrix("guaardvark://pair?v=1&c=x")
    size = len(m)
    assert size % 4 == 1 and all(len(row) == size for row in m)
    for ox, oy in ((0, 0), (size - 7, 0), (0, size - 7)):
        assert all(m[oy][ox + i] and m[oy + 6][ox + i] and m[oy + i][ox] and m[oy + i][ox + 6] for i in range(7))
        assert m[oy + 3][ox + 3] and not m[oy + 1][ox + 1]


@pytest.mark.parametrize("length", [1, 17, 60, 140, 260])
def test_codes_decode_to_the_same_text(length):
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    text = ("guaardvark://pair?v=1&c=Zm9vYmFy&n=box&l=http://10.42.0.1:8211&r=https://box.tail1234.ts.net" * 8)[:length]
    m = np.array(qr.matrix(text), dtype=np.uint8)
    img = cv2.resize(np.pad(255 - m * 255, 4, constant_values=255), None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
    decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(img)
    assert decoded == text


def test_svg_has_a_quiet_zone():
    svg = qr.svg("hello")
    assert svg.startswith("<svg") and 'viewBox="0 0 29 29"' in svg
