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


def test_link_whose_label_is_a_url_shows_the_destination():
    # Discord refuses masked links with URL labels; show where clicking goes.
    html = '<p><a href="https://l.facebook.com/l.php?u=https%3A%2F%2Ftracked.example%2F&h=x">https://forms.gle/abc</a></p>'
    assert md(html) == "https://tracked.example/"


def test_tracking_redirects_are_unwrapped():
    html = '<p><a href="https://l.facebook.com/l.php?u=https%3A%2F%2Fevent.example%2Fpage&h=x">Register</a></p>'
    assert md(html) == "[Register](https://event.example/page)"


def test_ordered_list_with_quill_indent():
    html = (
        "<ol><li>one</li><li class='ql-indent-1'>one.a</li><li class='ql-indent-1'>one.b</li>"
        "<li>two</li><li class='ql-indent-1'>two.a</li></ol>"
    )
    assert md(html) == "1. one\n  1. one.a\n  2. one.b\n2. two\n  1. two.a"


def test_list_then_paragraph_needs_no_blank_line():
    # Verified in Discord: a line after a list is not pulled into the last item.
    assert md("<p>Intro</p><ul><li>a</li><li>b</li></ul><p>after</p>") == "Intro\n- a\n- b\nafter"


def test_quill2_mixed_list():
    html = '<ol><li data-list="bullet">dot</li><li data-list="ordered">num</li></ol>'
    assert md(html) == "- dot\n\n1. num"


def test_headings():
    assert md("<h1>Big</h1><h3>Small</h3><h5>Tiny</h5>") == "# Big\n### Small\n**Tiny**"


def test_images_are_numbered_markers():
    result = html_to_markdown(f'<p>QR CODE</p><p><img src="{png_uri()}"><img src="{png_uri()}"></p>', BASE)
    assert result.markdown == "QR CODE\n\\[Image 1\\] \\[Image 2\\]"
    assert [i.number for i in result.images] == [1, 2]


def test_inline_image_marker_spacing():
    assert md(f'<p>scan <img src="{png_uri()}" alt="QR"> now</p>') == "scan \\[Image 1: QR\\] now"


def test_quill_cursor_is_removed():
    assert md('<p>a<span class="ql-cursor">\ufeff</span>b</p>') == "ab"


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
    assert md(html) == "1. one\n   - a\n     - deep\n2. two\nafter"


def test_formatting_around_block_content_is_dropped():
    html = "<p><strong><table><tr><td><strong>score</strong></td><td>A</td></tr></table></strong></p>"
    assert md(html) == "**score** | A"


def test_touching_runs_with_different_markers_are_separated():
    # 4006: <strong><em>a</em></strong><strong>b</strong> used to give "***a*****b**"
    assert md("<p><strong><em>a</em></strong><strong>b</strong></p>") == "***a*b**"
    assert md("<p><em>a</em><strong>b</strong></p>") == "*a*\u200b**b**"


def test_formatted_link_label_is_hoisted():
    html = '<p>ดาวน์โหลดที่ <a href="https://d.example/x"><strong>Parent Consent</strong></a><strong> </strong></p>'
    assert md(html) == "ดาวน์โหลดที่ **[Parent Consent](https://d.example/x)**"


def test_formatted_url_label_shows_href():
    # 3967 / 3504: bold or italic+underline URL labels were rendered literally
    html = '<p>ได้ที่<a href="https://www.dhipaya.co.th/th/hospital"><strong> https://www.dhipaya.co.th/th/hospital</strong></a></p>'
    assert md(html) == "ได้ที่ https://www.dhipaya.co.th/th/hospital"
    html = '<p>(<a href="http://ce.example/InternCompany63.html"><em><u>http://ce.example/InternCompany.html</u></em></a>)</p>'
    assert md(html) == "(http://ce.example/InternCompany63.html)"


def test_nbsp_only_formatting_keeps_the_space():
    # 4006: <strong><em>"Films"</em></strong><em>&nbsp;&nbsp;</em><strong>ระหว่าง</strong>
    html = "<p><strong><em>Films</em></strong><em>&nbsp;&nbsp;</em><strong>ระหว่าง</strong></p>"
    assert md(html) == "***Films***\xa0\xa0**ระหว่าง**"


def test_urls_are_not_escaped_or_swallowed():
    assert md("<p>see https://x.example/a_b*c for info</p>") == "see https://x.example/a_b*c for info"
    # Discord would make "**หาก" part of the URL without the space
    html = '<p><strong>ที่</strong><a href="https://h.example/x"><strong>https://h.example/x</strong></a><strong>หาก</strong></p>'
    assert md(html) == "**ที่**https://h.example/x **หาก**"
    assert md('<p>(<a href="https://h.example/x">https://h.example/x</a>)</p>') == "(https://h.example/x)"


def test_adjacent_quill_lists_are_merged_and_nested():
    # 3504: an <ol> item followed by its children in a separate <ul>
    html = (
        "<ol><li>first</li></ol><ul><li class='ql-indent-1'>a</li><li class='ql-indent-1'>b</li></ul>"
        "<ol><li>second</li></ol><ul><li class='ql-indent-1'>c</li></ul><p>after</p>"
    )
    assert md(html) == "1. first\n  - a\n  - b\n2. second\n  - c\nafter"


def test_skipped_indent_levels_are_clamped():
    # 3504: bullet at level 0 whose children are at ql-indent-2, then one at ql-indent-1
    html = (
        "<ul><li>top</li><li class='ql-indent-2'>x</li><li class='ql-indent-2'>y</li>"
        "<li class='ql-indent-1'>z</li><li class='ql-indent-3'>deep</li></ul>"
    )
    assert md(html) == "- top\n  - x\n  - y\n  - z\n    - deep"


def test_top_level_kind_switch_starts_a_new_list():
    # Discord would show the bullet as "2." if it stayed in the same list
    html = "<ol><li>numbered</li></ol><ul><li class='ql-indent-1'>child</li><li>bullet</li></ul>"
    assert md(html) == "1. numbered\n  - child\n\n- bullet"


def test_list_starting_indented_is_unindented():
    assert md("<p>x</p><ul><li class='ql-indent-1'>a</li><li class='ql-indent-1'>b</li></ul>") == "x\n- a\n- b"


def test_top_level_numbering_continues_across_bullets():
    html = "<ol><li>a</li></ol><ul><li>note</li></ul><ol><li>b</li></ol>"
    assert md(html) == "1. a\n\n- note\n\n2. b"
    assert md('<ol start="4"><li>d</li><li>e</li></ol>') == "4. d\n5. e"


def test_br_before_nested_list_adds_no_blank_line():
    html = '<ul><li>parent<br type="_moz" /><ul><li>child</li></ul></li></ul>'
    assert md(html) == "- parent\n  - child"


def test_link_label_containing_url_with_junk_shows_href():
    # 3967: label "https://osda.kmitl.ac.th/service/accident /" (stray space)
    html = '<p><a href="https://osda.example/service/accident/">https://osda.example/service/accident /</a></p>'
    assert md(html) == "https://osda.example/service/accident/"
