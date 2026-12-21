import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

const django = 'http://localhost:8000';

export default defineConfig(({ command }) => ({
  plugins: [react()],
  // Django serves the built files from /static/.
  base: command === 'build' ? '/static/' : '/',
  server: { proxy: { '/api': django, '/admin': django, '/oauth': django, '/static': django } },
}));
