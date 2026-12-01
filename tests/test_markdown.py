from helpers import SPACER_GIF, png_uri

from ce_announce.markdown import html_to_markdown

BASE = "https://www.ce.kmitl.ac.th"


def md(html: str) -> str:
    return html_to_markdown(html, BASE).markdown


def test_quill_paragraphs_are_single_lines():
    assert md("<p>one</p><p>two</p>") == "one\ntwo"


def test_empty_paragraphs_are_blank_lines():
    assert md("<p>one</p><p><br></p><p>two</p>") == "one\n\ntwo"
    assert md("<p>one</p><p>&nbsp;</p><p>two</p>") == "one\n\ntwo"


def test_spacer_inside_text_paragraph_disappears():
    html = f'<p>first</p><p class="ql-align-justify"><img src="{SPACER_GIF}" />second</p>'
    assert md(html) == "first\nsecond"


def test_spacer_only_paragraph_is_a_blank_line():
    # On the site a <p> holding only a 1x1 image still occupies one (empty) line.
    assert md(f'<p>first</p><p><img src="{SPACER_GIF}"></p><p>second</p>') == "first\n\nsecond"


def test_br_is_a_line_break():
    assert md("<p>a<br>b</p>") == "a\nb"


def test_inline_formatting():
    assert md("<p><strong><u>Deadline</u></strong> <em>soon</em> <s>old</s></p>") == "**__Deadline__** *soon* ~~old~~"


def test_markdown_characters_are_escaped():
    assert md("<p>a*b_c~d|e`f</p>") == r"a\*b\_c\~d\|e\`f"
    assert md("<p>1. not a list</p><p>- nor this</p><p># nor a heading</p>") == "1\\. not a list\n\\- nor this\n\\# nor a heading"


def test_links():
    assert md('<p><a href="https://example.com/x">Form</a></p>') == "[Form](https://example.com/x)"
    assert md('<p><a href="https://example.com/x">https://example.com/x</a></p>') == "https://example.com/x"
    assert md('<p>see <a href="/Announcement">here</a>.</p>') == f"see [here]({BASE}/Announcement)."


def test_link_whose_label_is_a_url_shows_the_label():
    html = '<p><a href="https://l.facebook.com/l.php?u=https%3A%2F%2Ftracked.example%2F&h=x">https://forms.gle/abc</a></p>'
    assert md(html) == "https://forms.gle/abc"


def test_tracking_redirects_are_unwrapped():
    html = '<p><a href="https://l.facebook.com/l.php?u=https%3A%2F%2Fevent.example%2Fpage&h=x">Register</a></p>'
    assert md(html) == "[Register](https://event.example/page)"


def test_ordered_list_with_quill_indent():
    html = (
        "<ol><li>one</li><li class='ql-indent-1'>one.a</li><li class='ql-indent-1'>one.b</li>"
        "<li>two</li><li class='ql-indent-1'>two.a</li></ol>"
    )
    assert md(html) == "1. one\n  1. one.a\n  2. one.b\n2. two\n  1. two.a"


def test_bullet_list_then_paragraph_has_blank_line():
    # Discord keeps adding lines to a list item until a blank line.
    assert md("<p>Intro</p><ul><li>a</li><li>b</li></ul><p>after</p>") == "Intro\n- a\n- b\n\nafter"


def test_quill2_mixed_list():
    html = '<ol><li data-list="bullet">dot</li><li data-list="ordered">num</li></ol>'
    assert md(html) == "- dot\n1. num"


def test_headings():
    assert md("<h1>Big</h1><h3>Small</h3><h5>Tiny</h5>") == "# Big\n### Small\n**Tiny**"


def test_images_are_numbered_markers():
    result = html_to_markdown(f'<p>QR CODE</p><p><img src="{png_uri()}"><img src="{png_uri()}"></p>', BASE)
    assert result.markdown == "QR CODE\n\\[Image 1\\] \\[Image 2\\]"
    assert [i.number for i in result.images] == [1, 2]


def test_inline_image_marker_spacing():
    assert md(f'<p>scan <img src="{png_uri()}" alt="QR"> now</p>') == "scan \\[Image 1: QR\\] now"


def test_quill_cursor_is_removed():
    assert md('<p>a<span class="ql-cursor">﻿</span>b</p>') == "ab"


def test_emoji_image_inline():
    html = '<p>Contact <img src="https://fonts.gstatic.com/s/e/notoemoji/15.0/1f449/32.png" alt="👉"> page</p>'
    assert md(html) == "Contact 👉 page"


def test_adjacent_formatting_runs_are_merged():
    assert md("<p><strong>a</strong><strong>b</strong> <u>c</u><u>d</u></p>") == "**ab** __cd__"
    assert md("<p>a****b</p>") == r"a\*\*\*\*b"


def test_source_newlines_are_whitespace():
    assert md("<p>one\n   two</p><table><tr><td><strong>a<br />\n b</strong></td><td>c</td></tr></table>") == "one two\n**a b** | c"


def test_real_nested_lists():
    html = "<ol><li>one<ul><li>a<ul><li>deep</li></ul></li></ul></li><li>two</li></ol><p>after</p>"
    assert md(html) == "1. one\n   - a\n     - deep\n2. two\n\nafter"


def test_formatting_around_block_content_is_dropped():
    html = "<p><strong><table><tr><td><strong>score</strong></td><td>A</td></tr></table></strong></p>"
    assert md(html) == "**score** | A"
