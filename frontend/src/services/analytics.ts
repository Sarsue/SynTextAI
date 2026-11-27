import { useEffect } from 'react';

/**
 * Analytics, self-hosted.
 *
 * SyntextAI used to send product analytics to PostHog Cloud. A self-hosted
 * install should not phone home, so this is a no-op client: it keeps the same
 * surface the app calls (capture, identify, register, ...) and does nothing.
 *
 * To add analytics on your own install, point these methods at your own
 * instance (self-hosted PostHog, Plausible, Umami, or anything else). Nothing
 * else in the app needs to change, because every call already goes through
 * here.
 */

export interface PostHogConfig {
  debugMode?: boolean;
  userId?: string;
  sessionId?: string;
}

export interface AnalyticsClient {
  capture: (event: string, properties?: Record<string, any>) => void;
  identify: (id: string, properties?: Record<string, any>) => void;
  register: (properties: Record<string, any>) => void;
  reset: () => void;
  debug: () => void;
  flush: () => void;
}

const noop: AnalyticsClient = {
  capture: () => {},
  identify: () => {},
  register: () => {},
  reset: () => {},
  debug: () => {},
  flush: () => {},
};

export function initPostHog(_config: PostHogConfig = {}): AnalyticsClient {
  return noop;
}

export function trackPageView(_url: string, _referrer: string = ''): void {}

export function usePostHog(_config?: PostHogConfig): AnalyticsClient {
  useEffect(() => {}, []);
  return noop;
}

export default noop;
