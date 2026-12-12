// EN/ES UI strings (spec 14). The user's locale comes from /v1/me.
const en = {
  home: "Home", calls: "Calls", jobs: "Job sheet", callbacks: "Callbacks", contacts: "Contacts",
  settings: "Settings", billing: "Billing", signOut: "Sign out",
  callsToday: "Calls today", emergencies: "Emergencies", bookings: "Bookings", visitsToday: "Visits today",
  openCallbacks: "Open callbacks", recovered: "Revenue recovered (month)", recentCalls: "Recent calls",
  caller: "Caller", outcome: "Outcome", triage: "Urgency", duration: "Length", summary: "Summary",
  transcript: "Transcript", recording: "Recording", noRecording: "No recording", callBack: "Call back",
  status: "Status", window: "Window", customer: "Customer", address: "Address", technician: "Technician",
  notes: "Notes", save: "Save", edit: "Edit", cancel: "Cancel", unassigned: "Unassigned",
  due: "Due", reason: "Reason", done: "Done", markDone: "Mark done", name: "Name", phone: "Phone",
  myJobs: "My jobs today", onCall: "On call", offCall: "Off call", enRoute: "On my way",
  start: "Start job", complete: "Complete", invoice: "Invoice amount ($)", map: "Map",
  recentTransfers: "Recent transfers", noJobs: "No jobs today.", ownerOnly: "Only the owner can see billing.",
  plan: "Plan", minutes: "Minutes used", usage: "Usage this month", team: "Team", oncallNow: "On call now",
  company: "Company", notFound: "Not found", loading: "Loading…", live: "Live",
};
type Dict = typeof en;
const es: Dict = {
  home: "Inicio", calls: "Llamadas", jobs: "Trabajos", callbacks: "Devoluciones", contacts: "Contactos",
  settings: "Ajustes", billing: "Facturación", signOut: "Salir",
  callsToday: "Llamadas hoy", emergencies: "Emergencias", bookings: "Citas", visitsToday: "Visitas hoy",
  openCallbacks: "Devoluciones pendientes", recovered: "Ingresos recuperados (mes)", recentCalls: "Llamadas recientes",
  caller: "Cliente", outcome: "Resultado", triage: "Urgencia", duration: "Duración", summary: "Resumen",
  transcript: "Transcripción", recording: "Grabación", noRecording: "Sin grabación", callBack: "Devolver llamada",
  status: "Estado", window: "Horario", customer: "Cliente", address: "Dirección", technician: "Técnico",
  notes: "Notas", save: "Guardar", edit: "Editar", cancel: "Cancelar", unassigned: "Sin asignar",
  due: "Vence", reason: "Motivo", done: "Hecho", markDone: "Marcar hecho", name: "Nombre", phone: "Teléfono",
  myJobs: "Mis trabajos de hoy", onCall: "De guardia", offCall: "Fuera de guardia", enRoute: "En camino",
  start: "Empezar", complete: "Completar", invoice: "Monto facturado ($)", map: "Mapa",
  recentTransfers: "Transferencias recientes", noJobs: "No hay trabajos hoy.",
  ownerOnly: "Solo el dueño puede ver la facturación.", plan: "Plan", minutes: "Minutos usados",
  usage: "Uso este mes", team: "Equipo", oncallNow: "De guardia ahora", company: "Empresa",
  notFound: "No encontrado", loading: "Cargando…", live: "En vivo",
};

export type T = Dict;
export function dict(locale: string | undefined): T {
  return locale === "es" ? es : en;
}
