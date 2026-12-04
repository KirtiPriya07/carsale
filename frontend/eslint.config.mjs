import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
    // Vendored third-party components (ADR-0028 library-first): installed from the shadcn / React Bits registries,
    // updated by re-running the CLI, never hand-edited. Generated protocol/API types are also not ours to lint.
    "src/components/*.tsx",
    "src/components/ui/**",
    "src/lib/generated/**",
  ]),
]);

export default eslintConfig;
