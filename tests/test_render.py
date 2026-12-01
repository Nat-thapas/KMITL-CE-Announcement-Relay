from dataclasses import replace

from helpers import png_bytes, png_uri

from ce_announce.ce_api import Announcement, Attachment
from ce_announce.render import Appearance, build_message, discord_len, truncate_markdown

BASE = "https://www.ce.kmitl.ac.th"
PAGE = f"{BASE}/Announcement/Detail?AnnounceId=1"

ANNOUNCEMENT = Announcement(
    id=1,
    topic="Topic",
    html="<p>Hello</p>",
    category="ทั่วไป",
    owner="Staff",
    time="2026-12-01T03:33:24.000Z",
    last_update="2026-12-01T03:33:24.000Z",
    attachments=(),
    page_url=PAGE,
)


def build(**changes):
    return build_message(replace(ANNOUNCEMENT, **changes), BASE, Appearance(icon_url="https://icon"))


def test_basic_embed():
    message = build()
    (embed,) = message.payload["embeds"]
    assert embed["title"] == "Topic" and embed["url"] == PAGE and embed["description"] == "Hello"
    assert embed["author"] == {"name": "Staff", "icon_url": "https://icon"}
    assert embed["footer"] == {"text": "ทั่วไป"}
    assert embed["timestamp"] == "2026-12-01T03:33:24.000Z"
    assert message.payload["allowed_mentions"] == {"parse": []}
    assert message.files == []


def test_single_image_is_uploaded_and_embedded():
    message = build(html=f'<p>QR</p><p><img src="{png_uri()}"></p>')
    assert message.payload["embeds"][0]["image"] == {"url": "attachment://image1.png"}
    assert [f.filename for f in message.files] == ["image1.png"]
    assert message.payload_with_attachments()["attachments"] == [{"id": 0, "filename": "image1.png"}]


def test_gallery_of_four_then_list():
    html = "".join(f'<p><img src="{png_uri()}"></p>' for _ in range(6))
    message = build(html=html)
    embeds = message.payload["embeds"]
    assert len(embeds) == 4 and all(e["url"] == PAGE for e in embeds)
    assert [e["image"]["url"] for e in embeds] == [f"attachment://image{n}.png" for n in range(1, 5)]
    assert len(message.files) == 4
    description = embeds[0]["description"]
    assert f"**Images:**\n- [Image 5]({PAGE})\n- [Image 6]({PAGE})" in description


def test_images_section_is_above_attachments():
    html = "".join(f'<p><img src="{png_uri()}"></p>' for _ in range(5))
    attachments = (Attachment("doc.pdf", f"{BASE}/api/announcement/download/1"),)
    description = build(html=html, attachments=attachments).payload["embeds"][0]["description"]
    assert description.index("**Images:**") < description.index("**Attachments:**")
    assert description.endswith(f"- [doc.pdf]({BASE}/api/announcement/download/1)")


def test_remote_images_are_downloaded():
    html = '<p><img src="https://cdn.example/a.png"><img src="https://mail.google.com/x"></p>'
    fetched = {"https://cdn.example/a.png": ("image/png", png_bytes(100, 100))}
    message = build_message(replace(ANNOUNCEMENT, html=html), BASE, Appearance(), fetched.get)
    embed = message.payload["embeds"][0]
    assert embed["image"]["url"] == "attachment://image1.png"
    # the one that could not be downloaded links to the announcement instead
    assert f"- [Image 2]({PAGE})" in embed["description"]


def test_long_description_is_truncated_with_read_more():
    paragraphs = "".join(f"<p><strong>Paragraph {i}</strong> " + "ข้อความ " * 40 + "</p>" for i in range(60))
    attachments = tuple(Attachment(f"file{i}.pdf", f"{BASE}/api/d/{i}") for i in range(3))
    description = build(html=paragraphs, attachments=attachments).payload["embeds"][0]["description"]
    assert discord_len(description) <= 4096
    assert f"[Read the full announcement on the website]({PAGE})" in description
    assert description.endswith(f"- [file2.pdf]({BASE}/api/d/2)")


def test_many_attachments_are_capped():
    attachments = tuple(Attachment(f"file-with-a-long-name-{i}.pdf", f"{BASE}/api/announcement/download/{i}") for i in range(100))
    description = build(attachments=attachments).payload["embeds"][0]["description"]
    assert "more attachments" in description and discord_len(description) <= 4096


def test_truncate_closes_open_markup():
    text = "**" + "ก" * 200 + "**"
    result = truncate_markdown(text, 100, " …")
    assert discord_len(result) <= 100
    assert result.endswith("** …") and result.count("**") == 2


def test_truncate_drops_partial_link():
    text = "intro [link text that is long](https://example.com/" + "x" * 200 + ")"
    assert truncate_markdown(text, 60, "…") == "intro…"


def test_truncate_prefers_line_boundary():
    text = "line one\nline two\n" + "x" * 100
    assert truncate_markdown(text, 40, "…") == "line one\nline two…"


def test_long_title_is_clipped():
    assert len(build(topic="ก" * 300).payload["embeds"][0]["title"]) == 256
