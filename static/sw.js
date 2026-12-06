self.addEventListener('install',()=>self.skipWaiting());self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));self.addEventListener('fetch',()=>{});
// Nessuna cache di prenotazioni, messaggi, sessioni o risposte API.
