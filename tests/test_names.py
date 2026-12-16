"""Titles are stripped from contact names unless the role is professional."""
from privpkg.generator.names import contact_name, has_title, strip_titles


def test_strip_titles():
    assert strip_titles("Dipl.-Ing. Lea-Sophie Stoiber") == "Lea-Sophie Stoiber"
    assert strip_titles("Herr Ferdinand Köck") == "Ferdinand Köck"
    assert strip_titles("Univ.Prof. Dr. Adelinde Ullmann") == "Adelinde Ullmann"
    assert strip_titles("Prof. Klaus-Werner Holt MBA.") == "Klaus-Werner Holt"
    assert strip_titles("Ing. Goran Bender B.A.") == "Goran Bender"
    assert strip_titles("Dr Toby Wheeler") == "Toby Wheeler"
    assert strip_titles("Drake Miller") == "Drake Miller"
    assert has_title("Ms Diana Brown") and not has_title("Diana Brown")


def test_professional_roles_keep_their_title():
    assert contact_name("Dr. Eva Maier", "doctor") == "Dr. Eva Maier"
    assert contact_name("Dr. Eva Maier", "General practitioner") == "Dr. Eva Maier"
    assert contact_name("Dr. Eva Maier", "close friend") == "Eva Maier"
