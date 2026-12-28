# Plan: Make ConfigurationBuilder fields optional and align layout

## Scope
File: `frontend/src/pages/projectList.tsx` — `ConfigurationBuilder` component (lines 147–247) and `buildConfigurationString` function (lines 43–51).

No backend changes needed. The backend already treats `configurations` as optional (`list[str] | None = None` at `projects.py:348`).

## Changes

### 1. Update `buildConfigurationString` to handle empty/optional values
- Allow `matrix`, `ground`, `negs`, and `poss` to be empty
- Only include non-empty parts in the output string
- If nothing is selected, return an empty string (the Add button will be disabled in this case)

### 2. Make all ConfigurationBuilder fields optional
- **Matrix**: Default to empty string `''` instead of `'3x3'`. Add a blank placeholder option `<option value="">Select…</option>` at the top of the dropdown.
- **Ground/Base**: Default to empty string `''` instead of `'Ground'`. Add a blank placeholder option.
- **Max**: Keep default at `DEFAULT_CONFIG_MAX` (6) — this controls how many toggle buttons render, not a required value.
- **Toggle buttons**: No validation requiring at least one selection. Users can leave all unselected.
- **Add button**: Disabled only when the resulting configuration string would be completely empty (i.e., no matrix, no ground, and no numbers selected).

### 3. Align the layout
Current layout has inconsistent grouping. Restructure into a clean grid:

```
Row 1: [Matrix dropdown] [Custom matrix input (conditional)]
Row 2: [Ground/Base dropdown] [Max number input]
Row 3: Negative toggle buttons (flex-wrap row)
Row 4: Positive toggle buttons (flex-wrap row)
Row 5: [Add button]
```

Specific CSS/layout changes:
- Wrap Row 1 in a `flex gap-2 items-center` container
- Wrap Row 2 in a `flex gap-2 items-center` container with consistent widths
- Give Matrix and Ground/Base selects a fixed width class (e.g., `w-32`) so they align
- Give Max input a fixed width (e.g., `w-20`)
- Keep toggle button rows as `flex flex-wrap gap-1.5` with slightly more spacing
- Left-align the Add button instead of letting it stretch

### 4. Update `canAdd` logic
- Change from requiring `matrixValue !== ''` to allowing add when at least one field has a value
- New logic: `canAdd = (matrixValue || ground || negs.size > 0 || poss.size > 0)`

## Validation
- Verify the component renders with all fields empty initially
- Verify selecting only a matrix produces a valid config string like `"3x3"`
- Verify selecting only numbers produces a valid config string like `"-1,-2,+3"`
- Verify the Add button is disabled when nothing is selected
- Run `npm run lint` and `npm run typecheck` in `frontend/`

</parameter>