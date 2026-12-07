Una sesión sin proyecto empieza **sin elegir un proyecto**. Úsala para una pregunta rápida, una
prueba o una tarea puntual. TwiCC agrupa todas estas sesiones en **Sesiones sin proyecto**, en el
selector de proyectos de la parte superior de la barra lateral y en la página de inicio.

### Empezar una

Abre el menú **Nueva sesión** y elige **Sesión sin proyecto**. Cada elección empieza una sesión nueva e
independiente. En la paleta de comandos, **Nueva sesión sin proyecto** hace lo mismo.

### Sus archivos

Cada sesión sin proyecto tiene su propia carpeta de trabajo, vacía al principio. Dos sesiones sin
proyecto no comparten esta carpeta: una no ve los archivos de la otra. Una excepción: una sesión que
un agente crea desde una sesión sin proyecto trabaja en la misma carpeta que esa sesión.

Una sesión efímera sin proyecto también trabaja en una carpeta nueva. TwiCC elimina esta carpeta y
sus archivos cuando termina la ejecución, salvo que otra sesión la use. Pon el resultado que
necesitas en la respuesta final.

### Confianza

Cuando confías en una sesión, Claude Code y Codex cargan la configuración presente en sus archivos
(opciones, hooks, servidores MCP…) y se permiten todos los modos de permisos. Si no, esa configuración
se ignora y los modos sin salvaguardas (**Omitir permisos**, **YOLO**) se bloquean.

- **Configuración → Sesiones sin proyecto → Confiar en las nuevas sesiones sin proyecto** da la confianza
  de cada nueva sesión sin proyecto. Un cambio se aplica a las sesiones nuevas, y también a una
  sesión efímera sin proyecto en ejecución que trabaja en una carpeta nueva.
- Para una sesión existente, abre su menú y elige **Confianza…**.
- Una sesión que un agente crea desde una sesión sin proyecto comparte la confianza de esa sesión.

### Mover una sesión a un proyecto

Cuando el trabajo merece un proyecto, abre el menú de la sesión y elige **Mover a otro
proyecto…** (también puedes crear allí un proyecto nuevo). Si la sesión creó archivos (código,
notas, resultados…), marca **Copiar los archivos al proyecto** para llevarlos. Eliges los archivos
que se copian, su ubicación en el proyecto y los archivos existentes que se sobrescriben.

### El filtro “Todos los proyectos”

De forma predeterminada, la lista de la barra lateral del filtro **Todos los proyectos** incluye las
sesiones sin proyecto. Para quitarlas, desactiva **Incluir las sesiones sin proyecto en “Todos los
proyectos”** en **Configuración → Sesiones sin proyecto**. Esta opción se define por dispositivo. La
búsqueda, la cronología y la entrada **Sesiones sin proyecto** siempre las muestran.
