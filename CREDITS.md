# Créditos

Este proyecto reutiliza código de dos proyectos de grado de Ingeniería de Sistemas y Computación de la Universidad de los Andes. Los años de las citas son los de publicación del trabajo de grado en el repositorio institucional. Los dos repositorios de código se publican con la misma licencia académica:

> Este repositorio se publica con fines académicos.
> Si deseas reutilizar código o extender el sistema, por favor cita el proyecto y conserva los créditos correspondientes.

## Proyectos de origen

### Peña (2026): modelo afectivo para NAO V6

Peña Jaime, J. P. (2026). *Implementación de un modelo afectivo para el robot NAO V6 en interacciones sociales* [Trabajo de grado de pregrado, Universidad de los Andes]. https://hdl.handle.net/1992/78289

- Autor: **Juan Pablo Peña Jaime**
- Repo: https://github.com/juanppjaime/ArquitecturaEmocionalNAO
- Commit de referencia: `af42b33522d8eec01772cc737c2591c1560c061d`
- Qué se reutilizará: `behavior_renderer`, `context_node` y la función `transcribe` de `speech_2_text_node`.

### Murillo (2026): asistente personal con tool-calling

Murillo Cristancho, N. M. (2026). *Asistente Personal basado en robot NAO usando Interacción Humano-Robot* [Trabajo de grado de pregrado, Universidad de los Andes]. https://hdl.handle.net/1992/79467

- Autor: **Nicolas Migul Murillo Cristancho** (nombre tal como aparece en el README de su repo; la cita formal usa las iniciales N. M.)
- Repo: https://github.com/nicolas23589/PersonalAgentNAO
- Commit de referencia: `03af86b8c180804e9d2a911ca4c02344d8739ecb`
- Qué se reutilizará: el cliente de Vertex AI y Gemini con su configuración de credenciales.

## Relación entre los repos

`PersonalAgentNAO` (Murillo) es un fork de `ArquitecturaEmocionalNAO` (Peña), con trabajo significativamente distinto. El commit `af42b33` (el último de Peña) está en la historia de los dos repos.

- Commits de Peña: usuario de git `juanppjaime` (los mismos 7 commits en ambos repos).
- Commits de Murillo: usuarios de git `nicolas23589` y `nicolas.23589`, solo en `PersonalAgentNAO`.

Por eso el repo de donde se copia un archivo no dice quién lo escribió. El crédito de cada archivo se decide por su autoría real, revisada con `git log --follow` y `git blame` en la copia local del repo:

| Autoría real del archivo | Crédito |
|---|---|
| De Peña, sin cambios de Murillo | Peña |
| De Peña, modificado por Murillo | Peña y Murillo, indicando qué aportó cada uno |
| Nuevo de Murillo | Murillo |

## Dependencias (no se copian)

- SinfonIA: `naoqi_bringup2_SinfonIA` y los paquetes `naoqi_*` se usan como dependencias del workspace ROS 2.

## Archivos copiados o adaptados

Todavía no se ha copiado ningún archivo. Cada archivo copiado o adaptado se registra aquí y conserva en su cabecera los créditos originales, más el proyecto de origen, los autores, la URL del repo, el commit, la ruta original y qué se cambió.

| Archivo aquí | Autor(es) y aporte de cada uno | Repo | Commit | Ruta de origen | Cambios hechos aquí |
|---|---|---|---|---|---|
