/// <reference types="vite/client" />

interface ImportMetaEnv {
  // Sign-in is local now, so there are no VITE_FIREBASE_* values here. Add new
  // VITE_-prefixed client variables as the app needs them.
  readonly DEV: boolean;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
