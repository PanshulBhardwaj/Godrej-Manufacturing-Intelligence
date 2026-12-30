import js from '@eslint/js'
import ts from 'typescript-eslint'
import hooks from 'eslint-plugin-react-hooks'
import a11y from 'eslint-plugin-jsx-a11y'

export default ts.config({ ignores: ['dist', 'node_modules', 'test-results', 'playwright-report'] }, js.configs.recommended, ...ts.configs.recommended, a11y.flatConfigs.recommended, {
  plugins: { 'react-hooks': hooks },
  languageOptions: { parserOptions: { ecmaFeatures: { jsx: true } } },
  rules: {
    'react-hooks/rules-of-hooks': 'error',
    'no-undef': 'off',                                          // TypeScript checks this
    '@typescript-eslint/no-explicit-any': 'off',                // answers of the server are not typed yet; see Known limitations in the README
    '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_', caughtErrors: 'none', ignoreRestSiblings: true }],
    '@typescript-eslint/no-unused-expressions': ['error', { allowTernary: true, allowShortCircuit: true }],
    'jsx-a11y/label-has-associated-control': ['error', { controlComponents: ['Input', 'Select'], depth: 4 }],
    'no-empty': ['error', { allowEmptyCatch: false }],
    'max-len': ['warn', { code: 400, ignoreUrls: true, ignoreStrings: true, ignoreTemplateLiterals: true }],      // old lines are reported, new ones should stay short
  },
})
