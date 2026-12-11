<script lang="ts">
  /** The close and clear mark: two strokes in the text colour, matching the other line icons. */
  let { size = 16 }: { size?: number } = $props();
</script>

<svg width={size} height={size} viewBox="0 0 16 16" aria-hidden="true" focusable="false">
  <path d="M3.75 3.75l8.5 8.5m0-8.5l-8.5 8.5" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" />
</svg>
