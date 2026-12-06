# Design: Sentinel

The locked system. Every Hallmark run reads this first and pages share it. Change it on purpose; the file is the rule.

## System
- Genre: modern-minimal
- Shape of the first page: Stage hero with animated kubectl terminal + corner-tick pipeline + Footer (`/`); App screen (`/dashboard`)
- Theme: Rim (`rim: night`, paired with Martian Mono terminal typography)
- Axes: dark/mono/warm-copper · posture: committed

## Tokens
`src/styles/tokens.css` is the source of truth. The roles:
```css
:root {
  --color-paper: oklch(9% 0.008 75);
  --color-paper-2: oklch(12.5% 0.009 75);
  --color-paper-3: oklch(6.5% 0.007 75);
  --color-ink: oklch(94% 0.010 80);
  --color-ink-2: oklch(84% 0.011 80);
  --color-muted: oklch(68% 0.012 80);
  --color-rule: oklch(25% 0.010 78);
  --color-rule-2: oklch(35% 0.011 78);
  --color-accent: oklch(72% 0.17 45);
  --color-accent-ink: oklch(10% 0.02 45);
  --color-accent-soft: oklch(20% 0.045 45);
  --color-focus: oklch(78% 0.15 45);
  --color-cool: oklch(74% 0.12 250);
  --color-cool-soft: oklch(20% 0.035 250);
  --color-ok: oklch(76% 0.10 210);
  --color-ok-soft: oklch(20% 0.03 210);
  --color-warn: oklch(78% 0.15 70);
  --color-warn-soft: oklch(21% 0.045 70);
  --color-bad: oklch(68% 0.19 25);
  --color-bad-soft: oklch(21% 0.045 25);
  --font-display: "Martian Mono", ui-monospace, monospace;
  --font-body: "Martian Mono", ui-monospace, monospace;
  --font-outlier: "Martian Mono", ui-monospace, monospace;
  --radius-card: 0px;
  --radius-pill: 0px;
  --radius-chip: 0px;
  --rule-hair: 1px;
  --shadow-card: none;
}
```

## Controls
- Primary: warm copper-orange fill (`--color-accent`) with `--color-accent-ink` · `0px` square · `48px` on landing (`36px` on app screen)
- Secondary: `1px` `--color-rule-2` outline on `--color-paper-2` · `0px` square

## Motion
- Character: calm, instrumental (`--ease-out`); subtle staggered hero settle, scroll-triggered pipeline reveal, and stepped `kubectl` terminal playback with pause/replay and `MotionConfig reducedMotion="user"`.

## Exports
`src/styles/tokens.css` and `src/styles/base.css` imported via `src/index.css` (`@theme static` for Tailwind v4 utilities).
