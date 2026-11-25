"""core/calibracion.py: el cargador que comparten el game_manager y `calibrar`,
y la sesión de calibración con una cabeza y un operador falsos."""

import os
from pathlib import Path

import pytest
import yaml

from veoveo.core import calibracion as C

CONFIG = os.path.join(os.path.dirname(__file__), '..', 'config')
EJEMPLO = os.path.join(CONFIG, 'calibration.yaml')


def _completa(catalog):
    zonas = {'izquierda': {'yaw': 0.6, 'pitch': 0.1}, 'centro': {'yaw': 0.0, 'pitch': 0.1},
             'derecha': {'yaw': -0.6, 'pitch': 0.1}}
    objetos = {i: {'zona': 'izquierda' if k % 2 else 'derecha',
                   'mirar': {'yaw': round(0.1 * k, 3), 'pitch': 0.1},
                   'punto': {'x': 1.2, 'y': round(0.1 * k, 3), 'z': -0.1}}
               for k, i in enumerate(catalog.ids)}
    return {'calibrado': True, 'zonas': zonas, 'clase': {'yaw': 0.0, 'pitch': -0.15},
            'objetos': objetos}


def _escribir(tmp_path, cal, nombre='calibration.yaml'):
    p = tmp_path / nombre
    p.write_text(yaml.safe_dump(cal), encoding='utf-8')
    return p


# --- cargador -----------------------------------------------------------------

def test_el_ejemplo_del_repo_solo_avisa_que_no_esta_calibrado(catalogo_real):
    cal, alertas = C.cargar_calibracion(EJEMPLO, catalogo_real)
    assert len(alertas) == 1 and 'calibrado: false' in alertas[0]
    assert C.faltantes(cal, catalogo_real) == []   # completo, aunque de ejemplo
    assert C.errores_de_valores(cal) == []


def test_sin_archivo_avisa_y_sigue(tmp_path):
    cal, alertas = C.cargar_calibracion(tmp_path / 'calibration.yaml')
    assert cal == {} and 'Falta calibration.yaml' in alertas[0]


def test_completa_y_calibrada_no_avisa(tmp_path, catalog):
    _, alertas = C.cargar_calibracion(_escribir(tmp_path, _completa(catalog)), catalog)
    assert alertas == []


def test_calibrado_true_incompleto_avisa_lo_que_falta(tmp_path, catalog):
    cal = _completa(catalog)
    del cal['clase']
    del cal['objetos'][catalog.ids[0]]['punto']
    _, alertas = C.cargar_calibracion(_escribir(tmp_path, cal), catalog)
    assert len(alertas) == 1
    assert 'clase' in alertas[0] and f'{catalog.ids[0]} (punto)' in alertas[0]


def test_falta_una_zona_del_barrido(catalog):
    cal = _completa(catalog)
    del cal['zonas']['centro']
    assert C.faltantes(cal, catalog) == ['zona centro']
    assert not C.completa(cal, catalog)


def test_objeto_del_catalogo_sin_calibrar(tmp_path, catalog):
    cal = _completa(catalog)
    del cal['objetos'][catalog.ids[-1]]
    assert C.faltantes(cal, catalog) == [f'{catalog.ids[-1]} (zona, mirar, punto)']


@pytest.mark.parametrize('cambio, texto', [
    (lambda c: c['zonas']['izquierda'].update(yaw=3.0), 'yaw=3.0 fuera'),
    (lambda c: c['clase'].update(pitch=0.9), 'pitch=0.9 fuera'),
    (lambda c: c['zonas'].update(centro={'yaw': 'a', 'pitch': 0}), 'numéricos'),
    (lambda c: c['zonas'].update(arriba={'yaw': 0, 'pitch': 0}), 'no es una de las del barrido'),
    (lambda c: next(iter(c['objetos'].values())).update(zona='arriba'), "'arriba' no es una de"),
    (lambda c: next(iter(c['objetos'].values()))['punto'].update(x=12.0), 'más de 5.0 m'),
    (lambda c: next(iter(c['objetos'].values())).update(punto={'x': 1, 'y': 2}), '{x, y, z}'),
])
def test_valores_invalidos(tmp_path, catalog, cambio, texto):
    cal = _completa(catalog)
    cambio(cal)
    _, alertas = C.cargar_calibracion(_escribir(tmp_path, cal), catalog)
    assert any(texto in a for a in alertas), alertas


def test_archivo_de_calibrar_a_medias_dice_lo_que_falta(tmp_path, catalog):
    cal = _completa(catalog)
    del cal['clase']
    cal['calibrado'] = False
    p = tmp_path / 'calibration.yaml'
    p.write_text(C.a_yaml(cal), encoding='utf-8')
    _, alertas = C.cargar_calibracion(p, catalog)
    assert alertas == ['calibration.yaml está a medias (calibrado: false); le falta: clase']


def test_yaml_que_no_es_mapa(tmp_path):
    p = tmp_path / 'calibration.yaml'
    p.write_text('- 1\n- 2\n', encoding='utf-8')
    cal, alertas = C.cargar_calibracion(p)
    assert cal == {} and 'no es un mapa' in alertas[0]


# --- escritura ------------------------------------------------------------------

def test_a_yaml_ida_y_vuelta(tmp_path, catalog):
    cal = _completa(catalog)
    texto = C.a_yaml(cal)
    assert texto.startswith(C.ENCABEZADO)
    assert yaml.safe_load(texto) == cal
    p = tmp_path / 'c.yaml'
    p.write_text(texto, encoding='utf-8')
    assert C.es_generado(p)


def test_a_yaml_vacio_y_parcial(catalog):
    assert yaml.safe_load(C.a_yaml({})) == {'calibrado': False, 'zonas': {}, 'objetos': {}}
    parcial = {'zonas': {'izquierda': {'yaw': 0.5, 'pitch': 0.1}},
               'objetos': {'taza': {'zona': 'izquierda', 'mirar': {'yaw': 0.4, 'pitch': 0.2}}}}
    assert yaml.safe_load(C.a_yaml(parcial))['objetos'] == parcial['objetos']


def test_el_ejemplo_del_repo_no_es_generado():
    assert not C.es_generado(EJEMPLO)


@pytest.mark.parametrize('texto, punto', [
    ('1.2 0.9 -0.1', {'x': 1.2, 'y': 0.9, 'z': -0.1}),
    ('1.2, -0.5, 0', {'x': 1.2, 'y': -0.5, 'z': 0.0}),
])
def test_leer_punto(texto, punto):
    assert C.leer_punto(texto) == punto


@pytest.mark.parametrize('texto', ['1.2 0.9', '1,2 0,9 0,1', 'a b c', '9 0 0'])
def test_leer_punto_rechaza(texto):
    with pytest.raises(ValueError):
        C.leer_punto(texto)


# --- sesión con operador y cabeza falsos --------------------------------------------

class Cabeza:
    """Cabeza falsa: obedece a `mover` y cada lectura es fresca."""

    def __init__(self, yaw=0.0, pitch=0.0):
        self.pose = (yaw, pitch)
        self.viva = True

    def leer(self):
        return self.pose if self.viva else None

    def mover(self, yaw, pitch):
        self.pose = (yaw, pitch)


class Operador:
    """Responde con una lista de líneas; cada línea puede ser una función que
    actúa sobre la cabeza (mover a mano) antes de devolver el texto."""

    def __init__(self, lineas):
        self.lineas = list(lineas)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        if not self.lineas:
            raise EOFError
        linea = self.lineas.pop(0)
        return linea() if callable(linea) else linea


def _sesion(catalog, operador, cabeza, cal=None, guardados=None):
    zona_de = {i: ('izquierda' if k < 2 else 'derecha') for k, i in enumerate(catalog.ids)}
    guardados = guardados if guardados is not None else []
    return C.SesionCalibracion(
        catalog=catalog, zonas=list(C.ZONAS), zona_de=zona_de, entrada=operador,
        leer_cabeza=cabeza.leer, guardar=lambda c: guardados.append(C.a_yaml(c)),
        mover=cabeza.mover, imprimir=lambda *_: None, cal=cal if cal is not None else {})


def _respuestas_completas(catalog, cabeza):
    """Enter en cada pose (moviendo la cabeza a mano antes) y un punto por objeto."""
    lineas = []
    pasos = C.plan_de_pasos(list(C.ZONAS), catalog,
                            {i: ('izquierda' if k < 2 else 'derecha')
                             for k, i in enumerate(catalog.ids)})
    for k, p in enumerate(pasos):
        def a_mano(k=k):
            cabeza.pose = (round(0.1 * k - 0.5, 3), 0.05)
            return ''
        lineas.append(a_mano)
        if p.tipo == 'objeto':
            lineas.append(f'1.{k} 0.{k} -0.1')
    return lineas, pasos


def test_sesion_completa_queda_calibrada_y_pasa_el_cargador(tmp_path, catalog):
    cabeza = Cabeza()
    lineas, pasos = _respuestas_completas(catalog, cabeza)
    guardados = []
    cal = _sesion(catalog, Operador(lineas), cabeza, guardados=guardados).correr()
    assert cal['calibrado'] is True
    assert len(guardados) == len(pasos)               # guarda después de cada paso
    assert all('calibrado: false' in g for g in guardados[:-1])
    assert 'calibrado: true' in guardados[-1]
    p = tmp_path / 'calibration.yaml'
    p.write_text(guardados[-1], encoding='utf-8')
    leido, alertas = C.cargar_calibracion(p, catalog)
    assert alertas == []
    # Cada pose es la que tenía la cabeza al pulsar Enter.
    for k, paso in enumerate(pasos):
        esperado = {'yaw': round(0.1 * k - 0.5, 3), 'pitch': 0.05}
        if paso.tipo == 'zona':
            assert leido['zonas'][paso.id] == esperado
        elif paso.tipo == 'clase':
            assert leido['clase'] == esperado
        else:
            assert leido['objetos'][paso.id]['mirar'] == esperado
            assert leido['objetos'][paso.id]['punto'] == {'x': float(f'1.{k}'),
                                                         'y': float(f'0.{k}'), 'z': -0.1}


def test_orden_por_zona_y_clase_al_final(catalog):
    pasos = C.plan_de_pasos(['izquierda', 'derecha'], catalog,
                            {catalog.ids[0]: 'derecha', catalog.ids[1]: 'izquierda'})
    assert [(p.tipo, p.id) for p in pasos[:2]] == [('zona', 'izquierda'), ('objeto', catalog.ids[1])]
    assert [(p.tipo, p.id) for p in pasos[2:4]] == [('zona', 'derecha'), ('objeto', catalog.ids[0])]
    sin_zona = [p for p in pasos if p.tipo == 'objeto' and p.zona is None]
    assert {p.id for p in sin_zona} == set(catalog.ids[2:])
    assert pasos[-1] == C.Paso('clase', 'clase')


def test_empujones_mueven_la_cabeza_con_limites(catalog):
    cabeza = Cabeza(yaw=2.06, pitch=0.0)
    operador = Operador(['a', 'a', 'w', '', 'q'])
    cal = _sesion(catalog, operador, cabeza).correr(solo=['izquierda'])
    assert cal['zonas']['izquierda'] == {'yaw': 2.086, 'pitch': -0.05}   # tope de HeadYaw
    assert cal['calibrado'] is False


def test_salir_a_mitad_guarda_lo_hecho_sin_calibrar(catalog):
    cabeza = Cabeza(0.3, 0.1)
    guardados = []
    cal = _sesion(catalog, Operador(['', 'q']), cabeza, guardados=guardados).correr()
    assert cal['zonas'] == {'izquierda': {'yaw': 0.3, 'pitch': 0.1}}
    assert cal['calibrado'] is False
    assert 'calibrado: false' in guardados[-1]


def test_fin_de_entrada_es_salir(catalog):
    cal = _sesion(catalog, Operador([]), Cabeza()).correr()
    assert cal['calibrado'] is False and cal['zonas'] == {}


def test_omitir_deja_el_paso_pendiente(catalog):
    cabeza = Cabeza()
    lineas, _ = _respuestas_completas(catalog, cabeza)
    lineas[0] = 'o'                                    # omite la zona izquierda
    cal = _sesion(catalog, Operador(lineas), cabeza).correr()
    assert 'izquierda' not in cal['zonas'] and cal['calibrado'] is False


def test_punto_mal_escrito_se_vuelve_a_pedir(catalog):
    cabeza = Cabeza()
    operador = Operador(['', '1.2 0.3', '1.2 0.3 0.1', 'q'])
    cal = _sesion(catalog, operador, cabeza).correr(solo=[catalog.ids[0]])
    assert cal['objetos'][catalog.ids[0]]['punto'] == {'x': 1.2, 'y': 0.3, 'z': 0.1}
    assert sum('x y z' in p for p in operador.prompts) == 2


def test_sin_joint_states_no_guarda_pose(catalog):
    cabeza = Cabeza()
    cabeza.viva = False
    cal = _sesion(catalog, Operador(['', '', 'q']), cabeza).correr(solo=['izquierda'])
    assert cal['zonas'] == {}


def test_continuar_salta_lo_hecho_y_completa(catalog):
    cabeza = Cabeza(0.2, 0.1)
    cal = _completa(catalog)
    del cal['clase']
    operador = Operador([''])                          # solo queda la clase
    cal = _sesion(catalog, operador, cabeza, cal=cal).correr(continuar=True)
    assert cal['clase'] == {'yaw': 0.2, 'pitch': 0.1}
    assert cal['calibrado'] is True
    assert len(operador.prompts) == 1


def test_solo_rechaza_pasos_desconocidos(catalog):
    with pytest.raises(ValueError, match='desconocidos'):
        _sesion(catalog, Operador([]), Cabeza()).correr(solo=['techo'])


def test_objeto_sin_zona_en_la_plantilla_pregunta_la_zona(catalog):
    cabeza = Cabeza(0.1, 0.1)
    s = _sesion(catalog, Operador(['arriba', 'derecha', '', '1 0 0']), cabeza)
    s.zona_de = {}
    s.hacer(C.Paso('objeto', catalog.ids[0]))
    assert s.cal['objetos'][catalog.ids[0]]['zona'] == 'derecha'


# --- Qué archivo se carga: la calibración del salón no va al repo ---------------

def test_sin_calibracion_local_cae_al_ejemplo_y_avisa(tmp_path):
    (tmp_path / 'calibration.yaml').write_text('calibrado: false\n')
    ruta, aviso = C.resolver_calibracion(tmp_path, env={})
    assert ruta == tmp_path / 'calibration.yaml'
    assert 'ejemplo' in aviso and 'make calibrar' in aviso


def test_la_local_gana_al_ejemplo(tmp_path):
    (tmp_path / 'calibration.yaml').write_text('calibrado: false\n')
    (tmp_path / 'calibration.local.yaml').write_text('calibrado: true\n')
    assert C.resolver_calibracion(tmp_path, env={}) == (tmp_path / 'calibration.local.yaml', None)


def test_la_variable_y_el_parametro_ganan_a_la_local(tmp_path):
    (tmp_path / 'calibration.local.yaml').write_text('calibrado: true\n')
    env = {'VEOVEO_CALIBRATION': '/otra/cal.yaml'}
    assert C.resolver_calibracion(tmp_path, env=env) == (Path('/otra/cal.yaml'), None)
    assert C.resolver_calibracion(tmp_path, '/param.yaml', env=env) == (Path('/param.yaml'), None)
    assert C.resolver_calibracion(tmp_path, '  ', env={'VEOVEO_CALIBRATION': ''})[0] == \
        tmp_path / 'calibration.local.yaml'


def test_el_ejemplo_del_repo_sigue_sin_calibrar():
    """El calibration.yaml del repo es solo el ejemplo: si alguien lo calibra ahí, la
    calibración real terminaría en un repo público."""
    cal, _ = C.cargar_calibracion(Path(CONFIG) / 'calibration.yaml')
    assert cal.get('calibrado') is False


def test_la_calibracion_local_esta_ignorada_por_git():
    gi = (Path(CONFIG).resolve().parents[1] / '.gitignore').read_text(encoding='utf-8')
    assert '**/config/calibration.local.yaml*' in gi


# --- Objetos de hoy: calibrar solo los que están en el salón ------------------------

def test_objetos_de_sesion_vacio_es_todo_y_ordena_como_el_catalogo(catalog):
    assert C.objetos_de_sesion({}, catalog) == (None, [])
    assert C.objetos_de_sesion({'objetos': []}, catalog) == (None, [])
    ids = list(catalog.ids)
    pedidos = [ids[2], ids[0]]
    assert C.objetos_de_sesion({'objetos': pedidos}, catalog) == ([ids[0], ids[2]], [])
    hoy, errores = C.objetos_de_sesion({'objetos': [ids[0], 'jirafa']}, catalog)
    assert hoy == [ids[0]] and errores == ["objetos: 'jirafa' no está en catalog.yaml"]


def test_con_un_subconjunto_solo_faltan_esos_objetos(catalog):
    ids = list(catalog.ids)
    cal = {'zonas': {z: {'yaw': 0.0, 'pitch': 0.0} for z in C.ZONAS},
           'clase': {'yaw': 0.0, 'pitch': 0.0},
           'objetos': {ids[0]: {'zona': 'izquierda', 'mirar': {'yaw': 0.1, 'pitch': 0.0},
                                'punto': {'x': 1.0, 'y': 0.5, 'z': 0.0}}}}
    assert C.faltantes(cal, catalog, [ids[0]]) == []
    assert C.completa(cal, catalog, [ids[0]])
    assert C.faltantes(cal, catalog, [ids[0], ids[1]]) == [f'{ids[1]} (zona, mirar, punto)']
    assert not C.completa(cal, catalog)                   # con todo el catálogo, no


def test_el_plan_solo_recorre_los_objetos_de_hoy(catalog):
    ids = list(catalog.ids)
    zona_de = {i: 'izquierda' for i in ids}
    pasos = C.plan_de_pasos(list(C.ZONAS), catalog, zona_de, [ids[1]])
    assert [p.id for p in pasos if p.tipo == 'objeto'] == [ids[1]]
    assert [p.id for p in pasos if p.tipo != 'objeto'] == list(C.ZONAS) + ['clase']


def test_sesion_con_objetos_de_hoy_queda_calibrada_y_el_cargador_la_acepta(tmp_path, catalog):
    ids = list(catalog.ids)
    hoy = [ids[0]]
    cabeza = Cabeza()
    zona_de = {i: 'izquierda' for i in ids}
    pasos = C.plan_de_pasos(list(C.ZONAS), catalog, zona_de, hoy)
    lineas = []
    for p in pasos:
        lineas.append('')
        if p.tipo == 'objeto':
            lineas.append('1.0 0.5 0.0')
    guardados = []
    s = C.SesionCalibracion(
        catalog=catalog, zonas=list(C.ZONAS), zona_de=zona_de, entrada=Operador(lineas),
        leer_cabeza=cabeza.leer, guardar=lambda c: guardados.append(C.a_yaml(c)),
        mover=cabeza.mover, imprimir=lambda *_: None, objetos=hoy)
    assert s.correr()['calibrado'] is True
    p = tmp_path / 'calibration.local.yaml'
    p.write_text(guardados[-1], encoding='utf-8')
    assert C.cargar_calibracion(p, catalog, hoy)[1] == []
    # Con todo el catálogo, el mismo archivo dice lo que falta.
    assert any(ids[1] in a for a in C.cargar_calibracion(p, catalog)[1])


def test_generado_a_medias_pero_completo_para_hoy_no_alerta(tmp_path, catalog):
    """Calibrado con otra lista (calibrado: false), pero con todo lo de hoy: sirve."""
    ids = list(catalog.ids)
    cal = {'calibrado': False, 'zonas': {z: {'yaw': 0.0, 'pitch': 0.0} for z in C.ZONAS},
           'clase': {'yaw': 0.0, 'pitch': 0.0},
           'objetos': {ids[0]: {'zona': 'izquierda', 'mirar': {'yaw': 0.1, 'pitch': 0.0},
                                'punto': {'x': 1.0, 'y': 0.5, 'z': 0.0}}}}
    p = tmp_path / 'calibration.local.yaml'
    p.write_text(C.a_yaml(cal), encoding='utf-8')
    assert C.cargar_calibracion(p, catalog, [ids[0]])[1] == []
    assert C.cargar_calibracion(p, catalog)[1] != []


def test_session_yaml_trae_objetos_vacio_por_defecto():
    sesion = yaml.safe_load((Path(CONFIG) / 'session.yaml').read_text(encoding='utf-8'))
    assert sesion['objetos'] == []
