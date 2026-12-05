import '@mantine/core/styles.css';
import '@mantine/charts/styles.css';
import '@mantine/dates/styles.css';
import '@mantine/notifications/styles.css';
import './theme.css';
import React from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import { MantineProvider } from '@mantine/core';
import { Notifications } from '@mantine/notifications';
import { theme } from './theme';
import App from './App';
import { ROUTER_BASENAME } from './basePath';

createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    {/* Follows the computer's light/dark setting until the header toggle picks one (remembered per browser). */}
    <MantineProvider theme={theme} defaultColorScheme="auto">
      {/* Short popups, e.g. "Saved" after editing a signal (notifications.show from @mantine/notifications) */}
      <Notifications position="bottom-center" autoClose={4000} />
      <BrowserRouter basename={ROUTER_BASENAME}>
        <App />
      </BrowserRouter>
    </MantineProvider>
  </React.StrictMode>
);
