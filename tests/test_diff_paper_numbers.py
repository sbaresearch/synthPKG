from scripts.diff_paper_numbers import diff_macros, parse_macros


def test_parse_and_diff():
    old = parse_macros("\\newcommand{\\numA}{1}\n\\newcommand{\\numB}{0.5}\n\\newcommand{\\numC}{x}\n")
    new = parse_macros("\\newcommand{\\numA}{1}\n\\newcommand{\\numB}{0.6}\n\\newcommand{\\numD}{7}\n")
    changed, added, removed = diff_macros(old, new)
    assert changed == {"B": ("0.5", "0.6")} and added == {"D": "7"} and removed == {"C": "x"}
