'use strict';

function exportQobuzAudioSession() {
  if (location.origin !== 'https://play.qobuz.com') {
    alert('Abrí https://play.qobuz.com/discover con tu sesión iniciada y usá este marcador allí.');
    return;
  }
  try {
    const user = JSON.parse(localStorage.getItem('localuser') || 'null');
    const token = user && (user.token || user.user_auth_token);
    if (typeof token !== 'string' || !/^[A-Za-z0-9_.-]{20,2048}$/.test(token)) {
      alert('No encontré la sesión de audio. Iniciá sesión en el reproductor de Qobuz, reproducí una canción y volvé a usar el marcador.');
      return;
    }
    const text = '# Netscape HTTP Cookie File\n'
      + '# Music Ingest: sesión de audio de Qobuz. Archivo privado.\n'
      + 'play.qobuz.com\tFALSE\t/\tTRUE\t0\tuser_auth_token\t' + token + '\n';
    const url = URL.createObjectURL(new Blob([text], {type: 'text/plain;charset=utf-8'}));
    const link = document.createElement('a');
    link.href = url;
    link.download = 'qobuz-audio.cookies.txt';
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  } catch {
    alert('No pude leer la sesión de este reproductor. No se exportó ningún archivo.');
  }
}

for (const link of document.querySelectorAll('[data-qobuz-session-export]')) {
  link.href = 'javascript:' + encodeURIComponent('(' + exportQobuzAudioSession.toString() + ')();void 0');
  link.addEventListener('click', event => {
    event.preventDefault();
    document.getElementById('qobuz-export-status').textContent =
      'Arrastrá este enlace a la barra de marcadores (Ctrl + Shift + B). Después abrí https://play.qobuz.com/discover y hacé clic en ese marcador.';
  });
}
