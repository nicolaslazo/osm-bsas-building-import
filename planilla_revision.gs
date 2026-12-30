/**
 * Fecha automática para la planilla de revisión de edificios (Google Sheets).
 *
 * Instalación, una vez por planilla: Extensiones > Apps Script, borrar lo que haya en Código.gs,
 * pegar este archivo y guardar (ícono del disco). No pide permisos ni hay que ejecutar nada.
 * Conviene que la zona horaria de la planilla sea Buenos Aires (Archivo > Configuración).
 *
 * En las hojas "Sección N", cuando alguien pone el Estado en OK o Desaprobado, la columna Fecha
 * toma la fecha de ese momento; si lo cambia de una conclusión a la otra, la fecha se actualiza;
 * si lo vuelve a Pendiente o En revisión, la fecha se borra. Las columnas se buscan por su
 * encabezado (Estado, Fecha), así que sirve para todas las secciones aunque se agreguen columnas.
 * Corre para cualquiera que edite la planilla (no para quien solo puede verla o comentar).
 */

const CONCLUSIONES = ['OK', 'Desaprobado'];

function onEdit(e) {
  const hoja = e.range.getSheet();
  if (!/^Sección /.test(hoja.getName())) return;

  const encabezados = hoja.getRange(1, 1, 1, hoja.getLastColumn()).getValues()[0];
  const colEstado = encabezados.indexOf('Estado') + 1;
  const colFecha = encabezados.indexOf('Fecha') + 1;
  if (!colEstado || !colFecha) return;

  const r = e.range;
  if (colEstado < r.getColumn() || colEstado > r.getLastColumn()) return;
  // Una sola celda que quedó igual (se eligió el mismo estado): no tocar la fecha
  if (r.getNumRows() === 1 && r.getNumColumns() === 1 && e.oldValue === e.value) return;

  const primera = Math.max(r.getRow(), 2);
  const filas = r.getLastRow() - primera + 1;
  if (filas < 1) return;

  const estados = hoja.getRange(primera, colEstado, filas, 1).getValues();
  const celdasFecha = hoja.getRange(primera, colFecha, filas, 1);
  const fechas = celdasFecha.getValues();
  const ahora = new Date();
  const nuevas = estados.map(function (fila, i) {
    if (CONCLUSIONES.indexOf(fila[0]) === -1) return [''];
    return [ahora];
  });
  if (JSON.stringify(nuevas) === JSON.stringify(fechas)) return;
  celdasFecha.setValues(nuevas).setNumberFormat('yyyy-mm-dd');
}
