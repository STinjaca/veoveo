import os

from veoveo.core.prompts import PROMPTS, load_prompts, objetos_para_deteccion, objetos_para_prompt

CONFIG = os.path.join(os.path.dirname(__file__), '..', 'config')


def test_los_cuatro_prompts_cargan_con_version_y_temperatura_cero():
    prompts = load_prompts(CONFIG)
    assert set(prompts) == set(PROMPTS)
    assert {p.version for p in prompts.values()} == {'deteccion-v1', 'juez-v4', 'pista1-v1', 'pista2-v1'}
    assert all(p.temperatura == 0 for p in prompts.values())


def test_juez_para_adolescentes_y_con_todos_los_campos():
    juez = load_prompts(CONFIG)['juez']
    texto = juez.render(texto='la taza', id_elegido='taza',
                        objetos=objetos_para_prompt({'taza': ['taza', 'pocillo']}))
    assert 'de 13 a 17 años' in texto and 'natural para adolescentes' in texto
    assert '"la taza"' in texto and 'taza: taza, pocillo' in texto
    assert '{"objeto": id o null, "ambiguo": true|false, "reaccion": frase}' in texto


def test_pista1_pide_rasgos_y_pista_corta():
    texto = load_prompts(CONFIG)['pista1'].render(box_2d='[1, 2, 3, 4]')
    assert 'caja [1, 2, 3, 4]' in texto and 'máximo 8 palabras' in texto
    assert '"rasgos"' in texto and 'No describas personas' in texto


def test_pista2_sin_imagen_con_intentos_fallidos():
    texto = load_prompts(CONFIG)['pista2'].render(
        id_elegido='taza', rasgos='morada, con oreja', pista1='Es oscura.',
        intentos_fallidos='la pelota; el gorro')
    assert 'rasgos: morada, con oreja' in texto and '"Es oscura."' in texto
    assert 'sin acertar: la pelota; el gorro' in texto and 'máximo 10 palabras' in texto
    assert texto.endswith('{"pista": frase}.')


def test_deteccion_conjunto_cerrado_con_descripciones(catalog):
    texto = load_prompts(CONFIG)['deteccion'].render(objetos=objetos_para_deteccion(catalog))
    assert 'taza: taza roja de cerámica con asa; pelota: pelota roja pequeña' in texto
    assert 'box_2d [ymin, xmin, ymax, xmax]' in texto and 'No describas personas' in texto
    assert '[{"id": …, "visible": true|false, "box_2d": […]}]' in texto
