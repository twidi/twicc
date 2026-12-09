Un widget es una pequeña página que muestra una parte de un artefacto HTML en
favoritos: un indicador de un panel, un resumen, un control. Tú y el agente
deciden qué muestra. Lo tienes a la vista sin abrir el artefacto completo.

**Pídele uno a un agente.** Por ejemplo: «haz un widget para este artefacto
que muestre …, actualizándose cada 5 minutos». El agente escribe el widget
como un archivo junto al artefacto. Un artefacto puede tener varios widgets.

TwiCC nunca actualiza un widget por sí mismo: el widget se actualiza solo, así que indica
con qué frecuencia en tu petición. Un widget solo se ejecuta mientras su
página se muestra.

**Colócalo.** Los widgets pertenecen a artefactos en favoritos: primero añade
el artefacto a favoritos. Después:

- En la **vista de Artefactos**, la página que se muestra cuando no hay ningún
  artefacto seleccionado es tu **tablero de widgets**. Usa **Añadir un
  widget** para colocar uno, y **Editar widgets** para añadir más, moverlos,
  cambiar su tamaño o quitarlos. El tablero muestra los widgets de los
  artefactos que la barra lateral lista para el proyecto o el espacio de
  trabajo actual. Haz clic de nuevo en el artefacto abierto en la barra
  lateral para volver al tablero.
- En un inicio personalizado, elige **Editar este inicio** y luego **Añadir
  un módulo** → **Widget**. Un inicio muestra sus widgets sea cual sea el
  ámbito de su artefacto.

Cada widget tiene un encabezado con su nombre y dos botones: recargar el
widget y abrir su artefacto. Si el archivo del widget ya no existe, el widget
lo indica, y el agente puede volver a crearlo.

**El mismo acceso que su artefacto.** Un widget comparte los archivos del
artefacto, sus datos guardados (la carpeta `data/`) y sus permisos de red. Un
host que permites o deniegas para el artefacto queda permitido o denegado
para todos sus widgets, y al revés. Cuando un widget pide conectarse a un
nuevo host, el diálogo nombra el artefacto y el widget. Un widget nunca
obtiene más acceso que su artefacto.
