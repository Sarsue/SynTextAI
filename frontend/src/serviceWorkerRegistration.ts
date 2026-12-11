// Registers public/service-worker.js, which makes Syntext installable as an
// app and caches nothing. It was imported but never called before, and the
// file it named did not exist, so the app could not be installed anywhere.
//
// Registered after the page has loaded, so it never competes with the app for
// the network. If the page has already loaded by the time this runs, waiting
// for "load" would wait forever, so it registers straight away.
export function register() {
    if (!('serviceWorker' in navigator)) return;
    const go = () => navigator.serviceWorker
        .register('/service-worker.js', { scope: '/' })
        .catch((error) => console.warn('Service worker registration failed:', error));
    if (document.readyState === 'complete') go();
    else window.addEventListener('load', go, { once: true });
}
