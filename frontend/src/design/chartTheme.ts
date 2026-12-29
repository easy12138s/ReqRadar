import { tokens } from './tokens';

export const chartPalette = [
  tokens.color.accent,
  '#60A5FA',
  '#34D399',
  '#F59E0B',
  '#F87171',
  '#A78BFA',
];

export const chartTheme = {
  color: chartPalette,
  textStyle: {
    fontFamily: tokens.font.body,
    color: tokens.color.textTertiary,
    fontSize: 12,
  },
  axis: {
    axisLine: { lineStyle: { color: tokens.color.border } },
    axisTick: { lineStyle: { color: tokens.color.border } },
    splitLine: { lineStyle: { color: tokens.color.borderLight } },
    axisLabel: { color: tokens.color.textTertiary, fontSize: 11 },
  },
  tooltip: {
    backgroundColor: tokens.color.surface,
    borderColor: tokens.color.border,
    textStyle: { color: tokens.color.textPrimary, fontSize: 12 },
  },
};
