import { QueryClient } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Empty } from 'antd';
import dayjs from 'dayjs';
import { act } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { Providers } from '@/app/Providers';
import i18n, { storedLanguage } from '@/i18n';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { renderApp } from '@/test/renderApp';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'admin', language: 'en' };
const UNAUTHORIZED = { error: { code: 'unauthorized' } };

function api({ signedIn = true, language = 'en' } = {}) {
  return mockFetch({
    '/api/me': (_url, init) => {
      if (!signedIn) return jsonResponse(UNAUTHORIZED, 401);
      if (init.method === 'PATCH') {
        return jsonResponse({ ...PROFILE, ...JSON.parse(String(init.body)) });
      }
      return jsonResponse({ ...PROFILE, language });
    },
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
  });
}

const patches = (fetchMock: ReturnType<typeof api>) =>
  fetchMock.mock.calls.filter(([, init]) => init?.method === 'PATCH');

describe('language switch', () => {
  it('switches the sign-in page to Chinese without a reload', async () => {
    api({ signedIn: false });
    renderApp('/login');
    expect(await screen.findByRole('heading', { level: 1, name: 'Sign in' })).toBeInTheDocument();

    await userEvent.click(screen.getByText('中文'));

    expect(await screen.findByRole('heading', { level: 1, name: '登录' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /继续/ })).toBeInTheDocument();
    expect(document.documentElement.lang).toBe('zh-CN');
    expect(dayjs.locale()).toBe('zh-cn');
    expect(document.title).toBe('登录 · 邮件摘要');
    expect(localStorage.getItem('ui.language')).toBe('zh-CN');
  });

  it('keeps a guest choice on this browser only', async () => {
    const fetchMock = api({ signedIn: false });
    renderApp('/login');

    await userEvent.click(await screen.findByText('中文'));

    await screen.findByRole('heading', { level: 1, name: '登录' });
    expect(patches(fetchMock)).toHaveLength(0);
  });

  it('saves the choice to the profile when signed in', async () => {
    const fetchMock = api();
    renderApp('/settings');
    await screen.findByText('Ada');

    await userEvent.click(screen.getByText('中文'));

    await waitFor(() => expect(patches(fetchMock)).toHaveLength(1));
    const [input, init] = patches(fetchMock)[0]!;
    expect(String(input)).toBe('/api/me');
    expect(JSON.parse(String(init?.body))).toEqual({ language: 'zh-CN' });
    expect(screen.getByRole('heading', { level: 1, name: '设置' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '任务日志' })).toBeInTheDocument();
    expect(document.title).toBe('设置 · 邮件摘要');
  });

  it('applies the language saved in the profile', async () => {
    api({ language: 'zh-CN' });
    renderApp('/settings');

    expect(await screen.findByRole('heading', { level: 1, name: '设置' })).toBeInTheDocument();
    expect(localStorage.getItem('ui.language')).toBe('zh-CN');
  });

  it('switches back to English', async () => {
    api({ signedIn: false });
    await act(() => i18n.changeLanguage('zh-CN'));
    renderApp('/login');
    await screen.findByRole('heading', { level: 1, name: '登录' });

    await userEvent.click(screen.getByText('EN'));

    expect(await screen.findByRole('heading', { level: 1, name: 'Sign in' })).toBeInTheDocument();
    expect(dayjs.locale()).toBe('en');
  });
});

describe('Ant Design locale', () => {
  it('follows the language', async () => {
    api({ signedIn: false });
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <Providers queryClient={queryClient}>
        <Empty />
      </Providers>,
    );
    const description = { selector: '.ant-empty-description' };
    expect(screen.getByText('No data', description)).toBeInTheDocument();

    await act(() => i18n.changeLanguage('zh-CN'));

    expect(screen.getByText('暂无数据', description)).toBeInTheDocument();
  });
});

describe('stored language', () => {
  it('defaults to English whatever the browser language', () => {
    vi.spyOn(navigator, 'language', 'get').mockReturnValue('zh-CN');
    expect(storedLanguage()).toBe('en');
  });

  it('reads a saved choice and ignores unknown values', () => {
    localStorage.setItem('ui.language', 'zh-CN');
    expect(storedLanguage()).toBe('zh-CN');
    localStorage.setItem('ui.language', 'fr');
    expect(storedLanguage()).toBe('en');
  });
});
