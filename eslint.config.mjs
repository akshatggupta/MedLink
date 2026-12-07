import { defineConfig, globalIgnores } from "eslint/config"
import nextVitals from "eslint-config-next/core-web-vitals"
import nextTs from "eslint-config-next/typescript"

export default defineConfig([
  ...nextVitals,
  ...nextTs,
  {
    // Vendored shadcn/ui primitives: keep them as generated; report, don't fail.
    files: ["components/ui/**", "hooks/use-mobile.ts", "hooks/use-toast.ts"],
    rules: {
      "react-hooks/set-state-in-effect": "warn",
      "react-hooks/purity": "warn",
      "@typescript-eslint/no-unused-vars": "warn",
    },
  },
  globalIgnores([
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
    "node_modules/**",
    // Python / infra parts of the repo are linted by their own tools.
    "backend/**",
    "ml/**",
    "deploy/**",
    "docs/**",
    "scripts/**",
    "playwright-report/**",
    "test-results/**",
  ]),
])
