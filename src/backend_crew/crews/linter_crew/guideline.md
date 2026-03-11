# TypeScript Team Guidelines

## Naming Conventions
Use PascalCase for types, interfaces, and classes. Use camelCase for functions, variables, and methods.

### Good Example
```typescript
interface UserProfile {
  firstName: string;
  lastName: string;
}

function getUserProfile(userId: string): UserProfile {
  // implementation
}
```

### Bad Example
```typescript
interface user_profile {
  first_name: string;
  last_name: string;
}

function get_user_profile(user_id: string): user_profile {
  // implementation
}
```

---

## Type Safety
- Always use explicit types for function parameters and return values.
- Avoid using `any` type unless absolutely necessary (e.g., when gradually migrating JavaScript).
- Prefer `as const` assertions for literal values.
- Use type predicates (`value is Type`) in custom type guards.

### Rules
- **`no-explicit-any`** – Disallow the `any` type.
- **`prefer-as-const`** – Prefer `as const` over literal type annotation.
- **`explicit-function-return-type`** – Require explicit return types on functions and class methods.

### Example
```typescript
// ✅ Good
function parseInput(input: string): { value: number } | null {
  const num = Number(input);
  return isNaN(num) ? null : { value: num };
}

// ❌ Bad
function parseInput(input: string) {
  return Number(input) || null; // implicit return type
}
```

---

## Error Handling
All async functions must include proper error handling with try-catch blocks. For synchronous code, consider using `Result` types or throwing custom errors.

### Example
```typescript
async function fetchUserData(id: string): Promise<User> {
  try {
    const response = await fetch(`/api/users/${id}`);
    if (!response.ok) throw new Error(`HTTP error ${response.status}`);
    return await response.json();
  } catch (error) {
    console.error('Failed to fetch user data:', error);
    throw new Error('User data unavailable');
  }
}
```

---

## Import/Export Practices
- Use named exports instead of default exports.
- Group imports by type: external libraries, internal modules, types.
- Use absolute imports when possible (configured via `baseUrl` and `paths` in `tsconfig.json`).

### Good Practice
```typescript
import { Component, OnInit } from '@angular/core';
import { UserService } from '../services/user.service';
import type { User } from '../types/user.types';
```

### Bad Practice
```typescript
import UserService from '../services/UserService'; // default export
import { User } from '../types/user.types'; // mixing type and value
```

---

## Linting Issues (ESLint Rules)
We enforce the following linting rules to maintain code quality. Each issue will appear in the `lint_issues` section of the analysis report.

| Rule | Description | Severity |
|------|-------------|----------|
| `@typescript-eslint/no-unused-vars` | Disallow unused variables. | warning |
| `@typescript-eslint/explicit-function-return-type` | Require explicit return types. | error |
| `@typescript-eslint/no-explicit-any` | Disallow the `any` type. | error |
| `max-len` | Limit lines to 100 characters (excluding comments). | convention |
| `@typescript-eslint/consistent-type-imports` | Enforce `import type` for type-only imports. | warning |
| `no-console` | Disallow `console.log` (allow `console.error` in try-catch). | warning |
| `@typescript-eslint/no-floating-promises` | Ensure promises are handled appropriately. | error |

### Example lint issue report
```json
{
  "line": 42,
  "column": 10,
  "message": "Unused variable 'unusedVar'",
  "severity": "warning"
}
```

---

## Type Errors (Compiler Checks)
The TypeScript compiler (`tsc`) enforces strict type checking. Below are common errors you must avoid, with explanations and fixes.

| Error Code | Description | How to Fix |
|------------|-------------|------------|
| **TS2300** | Duplicate identifier (e.g., two interfaces with the same name in the same scope). | Rename one of the identifiers or use a namespace/module to avoid collision. |
| **TS2451** | Cannot redeclare block-scoped variable (e.g., using `let` or `const` with the same name twice in the same block). | Ensure variable names are unique within their scope. |
| **TS2341** | Property or method does not exist on type. | Ensure the property is correctly defined or use optional chaining. |
| **TS2322** | Type 'X' is not assignable to type 'Y'. | Check the expected type and adjust the value or add a type guard. |
| **TS2531** | Object is possibly 'null' or 'undefined'. | Use optional chaining (`?.`) or a conditional check. |
| **TS2339** | Property does not exist on type. | Verify the property name or import the correct type. |
| **TS2741** | Missing properties in object literal. | Add all required properties. |
| **TS2304** | Cannot find name (e.g., misspelled variable or missing import). | Check spelling or add the necessary import/declaration. |
| **TS2554** | Expected X arguments, but got Y (function called with wrong number of arguments). | Provide the correct number of arguments or mark optional parameters with `?`. |
| **TS7016** | Could not find a declaration file for module. | Install type definitions (`@types/package`) or add a declaration file. |

### Example duplicate identifier error report
```json
{
  "line": 12,
  "column": 10,
  "message": "Duplicate identifier 'User'.",
  "severity": "error"
}
```

### Example redeclaration error report
```json
{
  "line": 8,
  "column": 5,
  "message": "Cannot redeclare block-scoped variable 'count'.",
  "severity": "error"
}
```

---

## Improvement Suggestions (Best Practices & Refactoring)
Beyond errors and linting, we encourage code improvements that enhance maintainability and performance.

| Category | Suggestion | Example |
|----------|------------|---------|
| **Modern Syntax** | Use optional chaining (`?.`) and nullish coalescing (`??`). | `const name = user?.profile?.name ?? 'Anonymous';` |
| **Array Methods** | Prefer `map`, `filter`, `reduce` over imperative loops. | `const names = users.map(u => u.name);` |
| **Async/Await** | Avoid mixing `.then()` and `await`. Use `Promise.all` for parallel operations. | `const [a, b] = await Promise.all([p1, p2]);` |
| **Type Guards** | Use user-defined type guards to narrow types. | `function isUser(obj: any): obj is User { ... }` |
| **Object Shorthand** | Use property shorthand and destructuring. | `const { id, name } = user;` |
| **Avoid Complexity** | Keep functions small; extract complex logic into named functions. | Split a 50‑line function into smaller helpers. |

### Example improvement suggestion report
```json
{
  "line": 35,
  "message": "Function 'processData' is too complex (cyclomatic complexity 12).",
  "suggestion": "Break it into smaller functions like 'validateInput', 'transformData', and 'saveResult'."
}
```
