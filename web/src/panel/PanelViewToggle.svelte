<script lang="ts">
  import { onMount } from "svelte";
  import type { PanelView } from "./deck";

  let {
    view,
    onChange,
    focus = false,
    deck = false,
  }: {
    view: PanelView;
    onChange: (view: PanelView) => void;
    /** Take keyboard focus on the pressed button when drawn: the other view's toggle was just used. */
    focus?: boolean;
    /** Drawn on the flight deck's dark instrument surface. */
    deck?: boolean;
  } = $props();

  let group: HTMLDivElement | undefined;
  onMount(() => {
    if (focus) group?.querySelector<HTMLButtonElement>('[aria-pressed="true"]')?.focus({ preventScroll: true });
  });
</script>

<div class="toggle" class:deck role="group" aria-label="Flight panel view" bind:this={group}>
  <button type="button" aria-pressed={view === "standard"} onclick={() => view !== "standard" && onChange("standard")}>Standard</button>
  <button type="button" aria-pressed={view === "deck"} onclick={() => view !== "deck" && onChange("deck")}>Flight deck</button>
</div>

<style>
  .toggle {
    display: inline-flex;
    flex: none;
    gap: 2px;
    padding: 2px;
    border-radius: var(--radius);
    background: var(--surface-2);
  }
  button {
    min-height: 32px;
    padding: 0 10px;
    border: 0;
    border-radius: var(--radius-sm);
    background: none;
    color: var(--text-dim);
    font-size: var(--fs-s);
    font-weight: 600;
    white-space: nowrap;
    cursor: pointer;
    transition: background-color 120ms, color 120ms, transform 120ms var(--ease-out);
  }
  @media (hover: hover) and (pointer: fine) {
    button:hover {
      color: var(--text);
    }
  }
  button:active {
    transform: scale(0.97);
  }
  button[aria-pressed="true"] {
    background: var(--surface-4);
    color: var(--text);
  }
  /* on the instrument surface: the label grey, and the pressed view in the deck's data white */
  .deck {
    background: #12161b;
    font-family: var(--deck-sans);
  }
  .deck button {
    font: 400 var(--fs-s) / 1 var(--deck-sans);
    color: var(--deck-label);
  }
  @media (hover: hover) and (pointer: fine) {
    .deck button:hover {
      color: var(--deck-data);
    }
  }
  .deck button[aria-pressed="true"] {
    background: #222a33;
    color: var(--deck-data);
  }
</style>
