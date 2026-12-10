import React, { createContext, useContext, useState, useEffect, useCallback } from 'react';
import { api, PlatformUserProfile, PlatformMfaChallenge } from '../services/api';

interface PlatformAuthContextType {
  platformUser: PlatformUserProfile | null;
  isPlatformAuthenticated: boolean;
  isPlatformLoading: boolean;
  loginStep1: (email: string, password: string) => Promise<PlatformMfaChallenge>;
  verifyMfaStep2: (challengeToken: string, code: string) => Promise<PlatformUserProfile>;
  logoutPlatform: () => Promise<void>;
  hasPermission: (perm: string) => boolean;
}

const PlatformAuthContext = createContext<PlatformAuthContextType | undefined>(undefined);

export const PlatformAuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [platformUser, setPlatformUser] = useState<PlatformUserProfile | null>(null);
  const [isPlatformLoading, setIsPlatformLoading] = useState<boolean>(true);

  const loadPlatformUser = useCallback(async () => {
    const token = localStorage.getItem('bandhsetu_platform_token');
    if (!token) {
      setPlatformUser(null);
      setIsPlatformLoading(false);
      return;
    }
    try {
      const me = await api.getPlatformMe();
      setPlatformUser(me);
    } catch {
      localStorage.removeItem('bandhsetu_platform_token');
      setPlatformUser(null);
    } finally {
      setIsPlatformLoading(false);
    }
  }, []);

  useEffect(() => {
    loadPlatformUser();
    const onUnauthorized = () => {
      localStorage.removeItem('bandhsetu_platform_token');
      setPlatformUser(null);
    };
    window.addEventListener('bandhsetu:platform_unauthorized', onUnauthorized);
    return () => window.removeEventListener('bandhsetu:platform_unauthorized', onUnauthorized);
  }, [loadPlatformUser]);

  const loginStep1 = async (email: string, password: string) => {
    return await api.platformLogin(email, password);
  };

  const verifyMfaStep2 = async (challengeToken: string, code: string) => {
    const res = await api.platformVerifyMfa(challengeToken, code);
    localStorage.setItem('bandhsetu_platform_token', res.access_token);
    setPlatformUser(res.user);
    return res.user;
  };

  const logoutPlatform = async () => {
    await api.platformLogout();
    setPlatformUser(null);
  };

  const hasPermission = useCallback(
    (perm: string) => {
      if (!platformUser) return false;
      if (platformUser.role === 'PLATFORM_OWNER') return true;
      return platformUser.permissions.includes(perm) || platformUser.permissions.includes('*');
    },
    [platformUser]
  );

  return (
    <PlatformAuthContext.Provider
      value={{
        platformUser,
        isPlatformAuthenticated: Boolean(platformUser),
        isPlatformLoading,
        loginStep1,
        verifyMfaStep2,
        logoutPlatform,
        hasPermission,
      }}
    >
      {children}
    </PlatformAuthContext.Provider>
  );
};

export const usePlatformAuth = (): PlatformAuthContextType => {
  const ctx = useContext(PlatformAuthContext);
  if (!ctx) throw new Error('usePlatformAuth must be used inside PlatformAuthProvider');
  return ctx;
};
