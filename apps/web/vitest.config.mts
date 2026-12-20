import { defineConfig } from 'vitest/config';

// Pure-logic unit tests only (no DOM): UI behaviour is covered by packages/ui.
export default defineConfig({
  test: {
    environment: 'node',
    include: ['src/**/*.test.ts'],
  },
});
