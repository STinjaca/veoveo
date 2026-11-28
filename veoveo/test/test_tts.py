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


@pytest.mark.parametrize('entra, sale', [
    ('¡Excelente, qué buen ojo! ¡Sí, era la botella!', '¡Excelente, qué buen ojo, sí, era la botella!'),
    ('Esa no es. ¡Ánimo!', 'Esa no es, ¡ánimo!'),
    ('No es eso. Puesto 3, ¿qué es?', 'No es eso, puesto 3, ¿qué es?'),
    ('¡Casi! Sigan intentando.', '¡Casi! Sigan intentando.'),     # exclamación a mitad: no
    ('¿Listos? ¡Aquí vamos!', '¿Listos? ¡Aquí vamos!'),           # pregunta a mitad: no
    ('Era la sombrilla.', 'Era la sombrilla.'),
])
def test_une_oraciones_cortas(entra, sale):
    assert preparar(entra, unir_oraciones=True) == sale


def test_no_une_frases_largas():
    largo = 'Esta es una frase bastante larga para el robot. Y esta otra también lo es bastante.'
    assert preparar(largo, unir_oraciones=True, unir_max_palabras=10) == largo


def test_unir_esta_apagado_por_defecto():
    assert preparar('Esa no es. ¡Ánimo!') == 'Esa no es. ¡Ánimo!'
