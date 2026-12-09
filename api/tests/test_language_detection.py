"""Document language detection (language/languages.detect_language).

The real measurement is the 24 benchmark documents (see the docstring there);
these pin the behaviour at the edges: short prose in each target language, and
text with no prose at all, which must stay unlabelled rather than be guessed.
"""
import pytest

from api.language.languages import TARGET, detect_language

SAMPLES = {
    "en": "You must deposit the tax withheld from your employees' wages by the next business day.",
    "fr": "Vous devez conserver vos registres pendant six ans après la fin de l'année à laquelle ils se rapportent.",
    "es": "Usted tiene que depositar los impuestos retenidos de los salarios de sus empleados el próximo día laborable.",
    "pt": "O responsável pelo tratamento notifica a violação de dados pessoais à autoridade de controlo competente.",
    "de": "Der Verantwortliche meldet die Verletzung des Schutzes personenbezogener Daten der zuständigen Aufsichtsbehörde.",
    "it": "Il titolare del trattamento notifica la violazione dei dati personali all'autorità di controllo competente.",
    "nl": "De verwerkingsverantwoordelijke meldt de inbreuk in verband met persoonsgegevens aan de toezichthoudende autoriteit.",
    "zh": "您有权聘请代理人代表您与国税局打交道，如果您负担不起，可以向低收入纳税人诊所寻求帮助。",
    "ru": "Вы имеете право нанять представителя для общения с налоговой службой от вашего имени.",
    "vi": "Bạn có quyền thuê người đại diện để làm việc với Sở Thuế Vụ thay mặt cho bạn.",
}


def test_every_target_language_has_a_sample():
    assert set(SAMPLES) == set(TARGET)


@pytest.mark.parametrize("code", sorted(SAMPLES))
def test_a_sentence_is_labelled_with_its_language(code):
    assert detect_language(SAMPLES[code]) == code


@pytest.mark.parametrize("text", [
    "",
    "   \n\n ",
    "GSZC7 3-5 TON 208-230/60/1 R-410A",
    "1  2  3  4  5  6,7  8  9  10  11,12",
])
def test_text_with_no_prose_is_left_unlabelled(text):
    assert detect_language(text) is None
