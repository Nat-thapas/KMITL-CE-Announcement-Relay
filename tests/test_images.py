from bs4 import BeautifulSoup
from helpers import SPACER_GIF, jpeg_bytes, png_bytes, png_uri

from ce_announce.images import Image, classify_image, image_dimensions, parse_data_uri

BASE = "https://www.ce.kmitl.ac.th"


def classify(html: str) -> Image | str:
    return classify_image(BeautifulSoup(html, "html.parser").img, BASE, number=1)


def test_dimensions():
    assert image_dimensions(parse_data_uri(SPACER_GIF)[1]) == (1, 1)
    assert image_dimensions(png_bytes(640, 480)) == (640, 480)
    assert image_dimensions(jpeg_bytes(800, 600)) == (800, 600)
    assert image_dimensions(b"not an image") is None


def test_spacer_gif_is_dropped():
    assert classify(f'<img src="{SPACER_GIF}">') == ""


def test_declared_tiny_size_is_dropped():
    assert classify(f'<img src="{png_uri()}" width="1" height="1">') == ""
    assert classify(f'<img src="{png_uri()}" style="width: 1px; height:1px">') == ""


def test_real_data_image():
    image = classify(f'<img src="{png_uri(295, 293)}" alt="QR">')
    assert isinstance(image, Image)
    assert image.mime == "image/png" and image.uploadable and image.filename == "image1.png"
    assert image.alt == "QR"


def test_emoji_images_become_their_alt_text():
    fb = '<img src="https://static.xx.fbcdn.net/images/emoji.php/v9/t77/1/16/203c.png" alt="‼️" height="16" width="16">'
    assert classify(fb) == "‼️"
    noto = '<img src="https://fonts.gstatic.com/s/e/notoemoji/15.0/1f449/32.png" alt="👉">'
    assert classify(noto) == "👉"
    custom = '<img src="https://lh7-us.googleusercontent.com/x" alt=":pepolove:" height="23" width="23">'
    assert classify(custom) == ":pepolove:"


def test_small_data_icon_without_alt_is_dropped():
    assert classify(f'<img src="{png_uri(20, 20)}">') == ""


def test_remote_and_relative_images():
    image = classify('<img src="/uploads/poster.jpg" width="450" height="562">')
    assert isinstance(image, Image) and image.url == f"{BASE}/uploads/poster.jpg" and not image.uploadable


def test_broken_images_are_dropped():
    assert classify("<img>") == ""
    assert classify('<img src="data:image/png;base64">') == ""
    assert classify('<img src="ftp://example.com/a.png">') == ""
