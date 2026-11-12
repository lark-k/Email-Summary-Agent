import type { ThemeConfig } from 'antd';

/** Brand and neutral colors; the CSS variables in `global.css` mirror these. */
export const palette = {
  primary: '#4F46E5',
  primaryHover: '#4338CA',
  primarySoft: '#EEF0FF',
  ink: '#0F172A',
  text: '#334155',
  muted: '#64748B',
  subtle: '#94A3B8',
  border: '#E4E7EE',
  borderSoft: '#EEF0F4',
  surface: '#FFFFFF',
  canvas: '#F5F6FA',
  success: '#12A150',
  warning: '#D97706',
  danger: '#DC2626',
} as const;

const fontFamily = [
  "'Inter Variable'",
  'Inter',
  '-apple-system',
  'BlinkMacSystemFont',
  "'Segoe UI'",
  "'PingFang SC'",
  "'Hiragino Sans GB'",
  "'Microsoft YaHei'",
  'sans-serif',
].join(', ');

export const theme: ThemeConfig = {
  token: {
    colorPrimary: palette.primary,
    colorInfo: palette.primary,
    colorSuccess: palette.success,
    colorWarning: palette.warning,
    colorError: palette.danger,
    colorTextBase: palette.ink,
    colorText: palette.ink,
    colorTextSecondary: palette.muted,
    colorTextTertiary: palette.subtle,
    colorBorder: palette.border,
    colorBorderSecondary: palette.borderSoft,
    colorBgLayout: palette.canvas,
    colorLink: palette.primary,
    fontFamily,
    fontSize: 14,
    borderRadius: 8,
    borderRadiusLG: 12,
    borderRadiusSM: 6,
    controlHeight: 34,
    boxShadow: '0 1px 2px rgba(15, 23, 42, 0.04), 0 4px 16px rgba(15, 23, 42, 0.06)',
    boxShadowSecondary: '0 4px 12px rgba(15, 23, 42, 0.08), 0 16px 40px rgba(15, 23, 42, 0.10)',
    motionDurationMid: '0.18s',
  },
  components: {
    Layout: {
      bodyBg: palette.canvas,
      siderBg: palette.surface,
      headerBg: 'transparent',
      headerHeight: 60,
      headerPadding: '0 28px',
    },
    Menu: {
      itemBg: 'transparent',
      itemColor: palette.text,
      itemHoverColor: palette.ink,
      itemHoverBg: '#F1F3F8',
      itemSelectedBg: palette.primarySoft,
      itemSelectedColor: palette.primaryHover,
      itemBorderRadius: 8,
      itemHeight: 38,
      itemMarginInline: 12,
      itemMarginBlock: 2,
      iconSize: 16,
      collapsedIconSize: 17,
      groupTitleColor: palette.subtle,
      groupTitleFontSize: 11,
      activeBarBorderWidth: 0,
    },
    Card: {
      headerFontSize: 15,
      paddingLG: 24,
    },
    Button: {
      fontWeight: 500,
      primaryShadow: '0 1px 2px rgba(79, 70, 229, 0.24)',
      defaultShadow: '0 1px 2px rgba(15, 23, 42, 0.04)',
    },
    Table: {
      headerBg: '#F8FAFC',
      headerColor: palette.muted,
      rowHoverBg: '#F8F9FD',
    },
    Tag: {
      defaultBg: '#F4F5F8',
    },
    Breadcrumb: {
      itemColor: palette.muted,
      lastItemColor: palette.ink,
      separatorColor: '#CBD2DC',
    },
    Dropdown: {
      paddingBlock: 8,
    },
  },
};
