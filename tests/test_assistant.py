from crawl import assistant, changes


def test_comparison_keeps_case_order_and_repeated_names():
    rows = [["Editor", "", "Avery"], ["", "", "Avery"]]
    result = assistant.compare(rows, [(1, "Editor Avery"), (2, "AVERY")])
    assert "Crawl 2" in result and "Source 2" in result
    assert "Crawl 1" not in result


def test_word_review_protects_logos_and_does_not_drop_same_named_credit():
    rows = [["", "", "Acme"], ["", "THANKS", ""], ["A", "", "B"],
            ["", "", ""], ["[Logo: Acme]", "", ""], ["Legal", "", ""]]
    source = list(enumerate(["Acme", "THANKS", "A B", "C", "Acme Logo", "Legal®"], 1))
    found = assistant.word_changes(rows, source, {i: [s] for i, s in source})
    assert [e.start for e in found] == [3, 5]
    assert not any(e.accepted for e in found)
    for edit in found:
        edit.accepted = True
    result, _, _ = changes.apply(rows, found)
    assert result[3][0] == "C" and result[5][0] == "[Logo: Acme]"
    assert result[-1][0] == "Legal®"


def test_only_allowed_chat_actions_are_proposed():
    rows = [["Editor", "", "Avery"], ["[Logo: Sample]", "", ""]]
    def action(text):
        return assistant.proposal(text, rows, [(0, 2)])[1]
    assert action('{"action":"jump","row":2}')[1] == 2
    assert action('{"action":"jump","row":3}') is None
    assert action('{"action":"replace","cell":"B2","value":"Name"}') is None
    assert action('{"action":"replace","cell":"D1","value":"Alex"}')[1] == {(0, 2): "Alex"}
    assert action('{"action":"format","options":{"bold":true}}')[1][1] == [(0, 2)]
    assert action('{"action":"format","options":{"size":-1}}') is None
    assert action('{"action":"save"}') is None


def test_redline_reading_uses_insertions_and_ignores_deletions(tmp_path):
    from zipfile import ZipFile
    path = tmp_path / "sample.docx"
    with ZipFile(path, "w") as doc:
        doc.writestr("word/document.xml", """<w:document xmlns:w="urn:w"><w:body>
        <w:p><w:r><w:t>Editor</w:t><w:tab/></w:r>
        <w:del><w:r><w:delText>Old</w:delText></w:r></w:del>
        <w:ins><w:r><w:t>New</w:t></w:r></w:ins></w:p></w:body></w:document>""")
    columns = {}
    assert assistant.source_lines(path, columns) == [(1, "Editor New")]
    assert columns == {1: ["Editor", "New"]}
