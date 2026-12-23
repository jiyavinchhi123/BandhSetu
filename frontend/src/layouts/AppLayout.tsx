import React, { useState, useEffect, useCallback } from 'react';
import { Outlet } from 'react-router-dom';
import { X } from 'lucide-react';
import { Sidebar } from '../components/common/Sidebar';
import { MobileNav } from '../components/common/MobileNav';
import { Header } from '../components/common/Header';
import { LanguageSelectModal } from '../components/common/LanguageSelectModal';
import { api, HealthResponse } from '../services/api';
import { useIsStandalone } from '../hooks/useIsStandalone';

export const AppLayout: React.FC = () => {
  const [searchTerm, setSearchTerm] = useState('');
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [isHealthLoading, setIsHealthLoading] = useState(false);
  const [isMobileDrawerOpen, setIsMobileDrawerOpen] = useState(false);
  const isStandalone = useIsStandalone();

  useEffect(() => {
    if (!isMobileDrawerOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setIsMobileDrawerOpen(false);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [isMobileDrawerOpen]);

  const checkBackendHealth = useCallback(async () => {
    setIsHealthLoading(true);
    try {
      const data = await api.checkHealth();
      setHealth(data);
    } catch {
      // Handled inside api.checkHealth fallback
    } finally {
      setIsHealthLoading(false);
    }
  }, []);

  useEffect(() => {
    checkBackendHealth();
    // Poll every 30 seconds
    const interval = setInterval(checkBackendHealth, 30000);
    return () => clearInterval(interval);
  }, [checkBackendHealth]);

  return (
    <div className="min-h-screen flex bg-[#FFF9F6] text-[#30232A] font-sans antialiased overflow-x-clip">
      {/* Desktop Sidebar (hidden on mobile) */}
      <Sidebar className="hidden md:flex" />

      {/* Mobile Navigation Drawer */}
      {isMobileDrawerOpen && (
        <div
          id="mobile-nav-drawer"
          role="dialog"
          aria-modal="true"
          aria-label="Mobile Navigation"
          className="md:hidden fixed inset-0 z-50 flex animate-fade-in"
        >
          <div
            className="fixed inset-0 bg-black/50 backdrop-blur-xs"
            onClick={() => setIsMobileDrawerOpen(false)}
          />
          <div className="relative z-10 flex h-full w-72 max-w-[85vw] bg-[#FFF9F6] shadow-2xl">
            <button
              type="button"
              onClick={() => setIsMobileDrawerOpen(false)}
              aria-label="Close navigation menu"
              className="absolute top-3 right-3 z-20 p-2 rounded-full text-[#786773] hover:text-[#A20D38] hover:bg-[#FCEDEC] transition-colors"
            >
              <X className="w-5 h-5" />
            </button>
            <Sidebar
              className="flex w-full h-full overflow-y-auto"
              onNavigate={() => setIsMobileDrawerOpen(false)}
            />
          </div>
        </div>
      )}

      {/* Main Content Area */}
      <div className={`flex-1 flex flex-col min-w-0 ${isStandalone ? 'pb-24 md:pb-8' : 'pb-8'} bg-[#FFF9F6]`}>
        <Header
          searchTerm={searchTerm}
          onSearchChange={setSearchTerm}
          onOpenMobileMenu={() => setIsMobileDrawerOpen(true)}
          isMobileMenuOpen={isMobileDrawerOpen}
        />

        <main className="flex-1 px-4 sm:px-6 lg:px-8 py-5 sm:py-6 max-w-7xl w-full mx-auto space-y-6">
          {/* Child Page Outlet */}
          <Outlet context={{ searchTerm, health, isHealthLoading, refreshHealth: checkBackendHealth }} />
        </main>

        {/* Footer */}
        <footer className="mt-auto pt-8 pb-4 text-center px-4 select-none">
          <div className="flex flex-col items-center justify-center gap-2 max-w-xl mx-auto">
            <div className="flex items-center justify-center gap-4 w-full">
              <div className="h-px bg-[#F0E1E1] flex-1 max-w-[120px]" />
              <p className="text-[11px] font-serif tracking-[0.25em] text-[#A20D38] uppercase font-bold">
                KEEPING THE BANDHEJ HERITAGE ALIVE
              </p>
              <div className="h-px bg-[#F0E1E1] flex-1 max-w-[120px]" />
            </div>
            <p className="text-xs text-[#786773] font-medium tracking-wide">
              © 2026 BandhSetu | All Rights Reserved | Made with <span className="text-[#A20D38]">❤️</span> by Jiya Vinchhi
            </p>
          </div>
        </footer>
      </div>

      {/* Mobile Bottom Navigation (visible on mobile only) */}
      <MobileNav />

      {/* Language Selection Modal (prompted after login or on request) */}
      <LanguageSelectModal />
    </div>
  );
};
