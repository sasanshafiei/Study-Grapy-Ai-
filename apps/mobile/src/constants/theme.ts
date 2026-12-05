/**
 * StudyGraph design tokens, ported from the web app's globals.css.
 *
 * The interface is drawn in one ink colour. The only hues on screen carry
 * meaning:
 *   - highlighter colours say where part of an answer came from
 *   - status colours say whether something is good, needs attention or failed
 *   - one blue marks data in charts
 */

import '@/global.css';

import { Platform } from 'react-native';

export const Colors = {
  light: {
    // Legacy aliases kept for the Expo starter components.
    text: '#141b2e',
    background: '#f3f5f8',
    backgroundElement: '#ffffff',
    backgroundSelected: '#ebeef3',
    textSecondary: '#434c63',

    page: '#f3f5f8',
    surface: '#ffffff',
    sunken: '#ebeef3',
    ink: '#141b2e',
    ink2: '#434c63',
    ink3: '#667085',
    rule: '#dce1e9',
    ruleStrong: '#bcc4d2',

    cover: '#141b2e',
    coverInk: '#e9ecf3',
    coverMuted: '#9aa3b8',
    coverActive: '#28324f',

    action: '#141b2e',
    actionInk: '#ffffff',

    hlClass: '#ffe97a',
    hlExternal: '#cde2fb',
    hlWeb: '#fbd5e3',
    markClass: '#eda100',
    markExternal: '#2a78d6',
    markWeb: '#e87ba4',

    series: '#2a78d6',
    seriesTrack: '#dbe8f9',
    grid: '#e4e8ee',
    axis: '#bcc4d2',

    good: '#0ca30c',
    goodInk: '#006300',
    goodWash: '#e5f4e4',
    warn: '#fab219',
    warnInk: '#7a4f00',
    warnWash: '#fdf1d4',
    crit: '#d03b3b',
    critInk: '#a82222',
    critWash: '#fbe9e9',

    focus: '#2a78d6',
  },
  dark: {
    text: '#e9ecf3',
    background: '#0c101c',
    backgroundElement: '#161c30',
    backgroundSelected: '#1f2740',
    textSecondary: '#b7bfd1',

    page: '#0c101c',
    surface: '#161c30',
    sunken: '#1f2740',
    ink: '#e9ecf3',
    ink2: '#b7bfd1',
    ink3: '#8d96ad',
    rule: '#2a3350',
    ruleStrong: '#3d4869',

    cover: '#090c16',
    coverInk: '#e9ecf3',
    coverMuted: '#8d96ad',
    coverActive: '#1f2740',

    action: '#e9ecf3',
    actionInk: '#141b2e',

    hlClass: '#5c4a10',
    hlExternal: '#1d3d6c',
    hlWeb: '#5f2942',
    markClass: '#c98500',
    markExternal: '#3987e5',
    markWeb: '#d55181',

    series: '#3987e5',
    seriesTrack: '#1c3257',
    grid: '#232c47',
    axis: '#3d4869',

    good: '#0ca30c',
    goodInk: '#5fd25f',
    goodWash: '#12301a',
    warn: '#fab219',
    warnInk: '#fbc54f',
    warnWash: '#3a2e0c',
    crit: '#d03b3b',
    critInk: '#f08a8a',
    critWash: '#3b1719',

    focus: '#6da7ec',
  },
} as const;

export type ThemeColor = keyof typeof Colors.light & keyof typeof Colors.dark;
/** Every token name, mapped to whatever colour the current theme uses. */
export type Palette = Record<ThemeColor, string>;

export const Fonts = Platform.select({
  ios: {
    sans: 'system-ui',
    serif: 'ui-serif',
    rounded: 'ui-rounded',
    mono: 'ui-monospace',
  },
  default: {
    sans: 'normal',
    serif: 'serif',
    rounded: 'normal',
    mono: 'monospace',
  },
  web: {
    sans: 'var(--font-display)',
    serif: 'var(--font-serif)',
    rounded: 'var(--font-rounded)',
    mono: 'var(--font-mono)',
  },
});

export const Spacing = {
  half: 2,
  one: 4,
  two: 8,
  three: 16,
  four: 24,
  five: 32,
  six: 64,
} as const;

export const Radius = {
  sm: 4,
  md: 6,
  lg: 8,
  xl: 12,
  pill: 999,
} as const;

export const BottomTabInset = Platform.select({ ios: 50, android: 80 }) ?? 0;
export const MaxContentWidth = 800;
