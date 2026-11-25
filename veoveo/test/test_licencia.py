"""La licencia del paquete es la del README (uso académico con atribución), no un TODO."""

import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]


def test_setup_y_package_xml_declaran_la_licencia_del_readme():
    setup = (RAIZ / 'veoveo' / 'setup.py').read_text(encoding='utf-8')
    lic = re.search(r"license='([^']*)'", setup).group(1)
    assert lic and 'TODO' not in lic and 'académico' in lic
    for xml in ('veoveo/package.xml', 'veoveo_interfaces/package.xml'):
        texto = (RAIZ / xml).read_text(encoding='utf-8')
        assert f'<license>{lic}</license>' in texto, xml
    assert '## Licencia' in (RAIZ / 'README.md').read_text(encoding='utf-8')
