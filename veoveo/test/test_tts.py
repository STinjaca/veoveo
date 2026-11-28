import pytest

from veoveo.core.tts import preparar


@pytest.mark.parametrize('entra, sale', [
    ('qué es?', '¿qué es?'),
    ('¿Qué es?', '¿Qué es?'),
    ('Puesto 3, qué es?', 'Puesto 3, ¿qué es?'),
    ('Puesto 3, ¿qué es?', 'Puesto 3, ¿qué es?'),
    ('qué es?.', '¿qué es?'),
    ('Muy bien!', '¡Muy bien!'),
    ('¡Sí, era la taza!', '¡Sí, era la taza!'),
    ('No es eso. Otra pista: es azul.', 'No es eso. Otra pista: es azul.'),
    ('Casi! Sigan intentando.', '¡Casi! Sigan intentando.'),
    ('Sí, era el termo!', '¡Sí, era el termo!'),
    ('Bien. Sí, era el termo!', 'Bien. ¡Sí, era el termo!'),
    ('Veo veo,', 'Veo veo,'),
    ('Nadie habló. A ver, puesto 4, qué crees que es?',
     'Nadie habló. A ver, puesto 4, ¿qué crees que es?'),
])
def test_aperturas_y_cierres(entra, sale):
    assert preparar(entra) == sale


def test_velocidad_se_antepone_una_vez():
    assert preparar('¿Qué es?', velocidad=85) == '\\rspd=85\\¿Qué es?'
    assert preparar('\\rspd=70\\¿Qué es?', velocidad=85) == '\\rspd=70\\¿Qué es?'


def test_la_apertura_va_despues_de_las_etiquetas():
    assert preparar('\\pau=200\\ qué es?') == '\\pau=200\\ ¿qué es?'


def test_sin_aperturas_ni_velocidad_no_cambia():
    assert preparar('qué es?', velocidad=100, aperturas=False) == 'qué es?'


def test_vacio():
    assert preparar('') == '' and preparar(None) == ''
