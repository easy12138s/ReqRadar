import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ConfigProvider, App as AntApp } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import App from './App';
import './index.css';

/** ReqRadar 设计系统 token — 与 antd 主题对齐，覆盖默认蓝色 */
const themeToken = {
  colorPrimary: '#0A0A0A',
  colorBgContainer: '#FFFFFF',
  colorBgLayout: '#F8F8F8',
  colorBorder: '#E2E2E2',
  colorText: '#111111',
  colorTextSecondary: '#555555',
  borderRadius: 5,
  fontFamily: "'Inter', 'Noto Sans SC', -apple-system, BlinkMacSystemFont, sans-serif",
  fontSize: 14,
  controlHeight: 32,
};

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

// 动态注入 Google Fonts（Inter / Noto Sans SC / JetBrains Mono）
const fontLink = document.createElement('link');
fontLink.rel = 'stylesheet';
fontLink.href =
  'https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Noto+Sans+SC:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap';
document.head.appendChild(fontLink);

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <ConfigProvider locale={zhCN} theme={{ token: themeToken }}>
        <AntApp>
          <BrowserRouter basename="/app/v2">
            <App />
          </BrowserRouter>
        </AntApp>
      </ConfigProvider>
    </QueryClientProvider>
  </StrictMode>,
);
