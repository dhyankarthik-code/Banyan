import { useEffect, useId, useMemo, useState } from "react";

import type { ModelOption } from "../lib/meeting";
import { Icon } from "./shell/icons";

interface ModelComboboxProps {
  value: string;
  onChange: (value: string) => void;
  models: ModelOption[];
  recommended: string | null;
  placeholder: string;
  ariaLabel: string;
  emptyOption?: string;
}

interface Row {
  value: string;
  model: ModelOption | null;
}

export default function ModelCombobox({
  value,
  onChange,
  models,
  recommended,
  placeholder,
  ariaLabel,
  emptyOption,
}: ModelComboboxProps) {
  const listId = useId();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState<string | null>(null);
  const [active, setActive] = useState(0);

  const rows = useMemo<Row[]>(() => {
    const ordered = recommended
      ? [...models].sort((a, b) => Number(b.id === recommended) - Number(a.id === recommended))
      : models;
    const q = (query ?? "").trim().toLowerCase();
    const matches = q
      ? ordered.filter(
          (m) => m.id.toLowerCase().includes(q) || m.label.toLowerCase().includes(q),
        )
      : ordered;
    const opts = matches.map((m) => ({ value: m.id, model: m }));
    return emptyOption && !q ? [{ value: "", model: null }, ...opts] : opts;
  }, [models, recommended, query, emptyOption]);

  const canList = models.length > 0;
  const expanded = open && canList;
  const optionId = (i: number) => `${listId}-opt-${i}`;

  useEffect(() => {
    if (!expanded) return;
    document.getElementById(`${listId}-opt-${active}`)?.scrollIntoView({ block: "nearest" });
  }, [listId, active, expanded]);

  function show() {
    setQuery(null);
    setActive(Math.max(0, rows.findIndex((r) => r.value === value)));
    setOpen(true);
  }

  function choose(row: Row) {
    onChange(row.value);
    setOpen(false);
    setQuery(null);
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!expanded) {
        show();
        return;
      }
      const step = e.key === "ArrowDown" ? 1 : -1;
      setActive((i) => (rows.length ? (i + step + rows.length) % rows.length : 0));
    } else if (e.key === "Enter" && expanded && rows[active]) {
      e.preventDefault();
      choose(rows[active]);
    } else if (e.key === "Escape" && expanded) {
      e.preventDefault();
      setOpen(false);
    }
  }

  return (
    <div className="cf-combo" data-open={expanded}>
      <div className="cf-combo__field">
        <input
          className="cf-input"
          role="combobox"
          aria-label={ariaLabel}
          aria-expanded={expanded}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={expanded && rows[active] ? optionId(active) : undefined}
          autoComplete="off"
          spellCheck={false}
          value={value}
          placeholder={placeholder}
          onChange={(e) => {
            onChange(e.target.value);
            setQuery(e.target.value);
            setActive(0);
            setOpen(true);
          }}
          onClick={() => (expanded ? setOpen(false) : show())}
          onBlur={() => setOpen(false)}
          onKeyDown={onKeyDown}
        />
        {canList && (
          <button
            type="button"
            className="cf-combo__toggle"
            tabIndex={-1}
            aria-label={expanded ? "Hide models" : "Show models"}
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => (expanded ? setOpen(false) : show())}
          >
            <Icon.chevron />
          </button>
        )}
      </div>

      {expanded && (
        <ul className="cf-combo__list" id={listId} role="listbox" aria-label={ariaLabel}>
          {rows.length === 0 && (
            <li className="cf-combo__empty">
              No listed model matches. It will still be used as typed.
            </li>
          )}
          {rows.map((row, i) => (
            <li
              key={row.value || "__empty__"}
              id={optionId(i)}
              role="option"
              className="cf-combo__opt"
              aria-selected={row.value === value}
              data-active={i === active}
              onMouseDown={(e) => e.preventDefault()}
              onMouseEnter={() => setActive(i)}
              onClick={() => choose(row)}
            >
              <span className="cf-combo__name">{row.model ? row.model.label : emptyOption}</span>
              {row.model && row.model.label !== row.model.id && (
                <span className="cf-combo__id">{row.model.id}</span>
              )}
              {row.model && row.model.id === recommended && (
                <span className="cf-combo__rec">Recommended</span>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
