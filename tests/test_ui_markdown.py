from local_notebook.ui_markdown import parse_markdown_blocks, tokenize_inline


def test_parse_markdown_blocks_handles_headings_lists_and_code():
    md = (
        "## Answer\n\n"
        "Here is a **summary** [1]:\n\n"
        "- First point with `code`\n"
        "- Second point\n\n"
        "### Details\n"
        "1. Step one\n\n"
        "```python\n"
        "print('hello')\n"
        "```"
    )
    blocks = parse_markdown_blocks(md)
    kinds = [kind for kind, _ in blocks]
    assert "h2" in kinds
    assert "h3" in kinds
    assert "bullet" in kinds
    assert "numbered" in kinds
    assert "code_block" in kinds

    code_blocks = [payload for kind, payload in blocks if kind == "code_block"]
    assert code_blocks == [("python", "print('hello')")]


def test_tokenize_inline_extracts_styles_and_citations():
    tokens = tokenize_inline("Use **qubits** with *superposition* and `H` gate [1, 2].")
    assert ("bold", "qubits") in tokens
    assert ("italic", "superposition") in tokens
    assert ("inline_code", "H") in tokens
    assert ("citation", "[1, 2]") in tokens
