import { useMemo } from 'react';
import Select, { StylesConfig } from 'react-select';
import { getAllStates, getDistricts } from 'india-state-district';

/** Searchable State + District pickers (Project List only).
 *
 * Values are stored as plain names ("Tamil Nadu", "Virudhunagar") so the
 * API/display need no codes; the state code is only used to look up the
 * district list. A stored value that is not in the dataset (legacy text)
 * is shown as its own option instead of disappearing. */

type LocationOption = { value: string; label: string; code?: string };

const ALL_STATES = getAllStates();

function stateFor(value: string) {
  return ALL_STATES.find((s) => s.name === value || s.code === value) || null;
}

function stateOptionFor(value: string): LocationOption | null {
  if (!value) return null;
  const found = stateFor(value);
  return found
    ? { value: found.name, label: found.name, code: found.code }
    : { value, label: value };
}

const selectStyles: StylesConfig<LocationOption, false> = {
  control: (base, state) => ({
    ...base,
    minHeight: 44,
    borderColor: state.isFocused ? '#A9E82F' : '#D8DBD2',
    borderRadius: 8,
    boxShadow: state.isFocused ? '0 0 0 2px #BAFF39' : 'none',
    fontSize: 16,
    backgroundColor: state.isDisabled ? '#EFF0EA' : '#fff',
    '&:hover': { borderColor: '#A9E82F' },
  }),
  menuPortal: (base) => ({ ...base, zIndex: 200 }),
  menu: (base) => ({ ...base, zIndex: 200 }),
  valueContainer: (base) => ({ ...base, padding: '2px 8px' }),
  placeholder: (base) => ({ ...base, color: '#9AA096' }),
  option: (base, state) => ({
    ...base,
    backgroundColor: state.isSelected ? '#1E3A5F' : state.isFocused ? '#EFF0EA' : '#fff',
    color: state.isSelected ? '#fff' : '#111827',
    fontSize: 15,
  }),
};

const commonProps = {
  isSearchable: true,
  isClearable: true,
  menuPortalTarget: typeof document !== 'undefined' ? document.body : null,
  styles: selectStyles,
  noOptionsMessage: () => 'No match found',
};

export function StateSelect({ id, value, onChange, disabled }: {
  id?: string;
  value: string;
  onChange: (state: string) => void;
  disabled?: boolean;
}) {
  const options = useMemo<LocationOption[]>(
    () => ALL_STATES.map((s) => ({ value: s.name, label: s.name, code: s.code })),
    [],
  );
  return (
    <Select<LocationOption, false>
      {...commonProps}
      inputId={id}
      aria-label="State"
      options={options}
      value={stateOptionFor(value)}
      onChange={(opt) => onChange(opt?.label ?? '')}
      placeholder="Search & select state"
      isDisabled={disabled}
    />
  );
}

export function DistrictSelect({ id, state, value, onChange, disabled }: {
  id?: string;
  state: string;
  value: string;
  onChange: (district: string) => void;
  disabled?: boolean;
}) {
  const options = useMemo<LocationOption[]>(() => {
    const found = stateFor(state);
    const list = found ? getDistricts(found.code) : [];
    const opts = list.map((d) => ({ value: d, label: d }));
    if (value && !list.includes(value)) opts.unshift({ value, label: value });
    return opts;
  }, [state, value]);
  const selected = value
    ? options.find((o) => o.value === value) || { value, label: value }
    : null;
  return (
    <Select<LocationOption, false>
      {...commonProps}
      inputId={id}
      aria-label="District"
      options={options}
      value={selected}
      onChange={(opt) => onChange(opt?.label ?? '')}
      placeholder={state ? 'Search & select district' : 'Select state first'}
      isDisabled={disabled || !state}
    />
  );
}

