import React, { useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { ShieldCheck, Lock, Mail, KeyRound, AlertCircle, RefreshCw } from 'lucide-react';
import { Card, Button, Input } from '../components/ui';
import { usePlatformAuth } from '../context/PlatformAuthContext';
import { api } from '../services/api';

export const DevConsoleLogin: React.FC = () => {
  const navigate = useNavigate();
  const location = useLocation();
  const { loginStep1, verifyMfaStep2 } = usePlatformAuth();

  const resolveSafeRedirectTarget = (): string => {
    const stateFrom = (location.state as { from?: string } | null)?.from;
    const storedFrom = sessionStorage.getItem('bandhsetu_platform_next');
    const candidate = stateFrom || storedFrom || '/dev-console';
    if (
      typeof candidate === 'string' &&
      candidate.startsWith('/dev-console') &&
      candidate !== '/dev-console/login' &&
      !candidate.includes('//')
    ) {
      return candidate;
    }
    return '/dev-console';
  };

  const [step, setStep] = useState<'credentials' | 'mfa'>('credentials');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [challengeToken, setChallengeToken] = useState('');
  const [maskedRecipient, setMaskedRecipient] = useState('');
  const [devCodeHint, setDevCodeHint] = useState<string | null>(null);
  const [mfaCode, setMfaCode] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showResendVerification, setShowResendVerification] = useState(false);
  const [isResending, setIsResending] = useState(false);
  const [resendNotice, setResendNotice] = useState<string | null>(null);

  const handleCredentialsSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setResendNotice(null);
    setShowResendVerification(false);
    setIsLoading(true);
    try {
      const res = await loginStep1(email.trim(), password);
      setChallengeToken(res.challenge_token);
      setMaskedRecipient(res.masked_recipient);
      setDevCodeHint(res.dev_mfa_code || null);
      setStep('mfa');
    } catch (err: any) {
      const msg = err?.message || 'Invalid platform credentials.';
      setError(msg);
      if (err?.code === 'EMAIL_VERIFICATION_REQUIRED' || msg.toLowerCase().includes('verify your email')) {
        setShowResendVerification(true);
      }
    } finally {
      setIsLoading(false);
    }
  };

  const handleMfaSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setIsLoading(true);
    try {
      await verifyMfaStep2(challengeToken, mfaCode.trim());
      const target = resolveSafeRedirectTarget();
      sessionStorage.removeItem('bandhsetu_platform_next');
      navigate(target, { replace: true });
    } catch (err: any) {
      setError(err.message || 'MFA verification failed.');
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#FFF9F6] flex items-center justify-center p-4">
      <div className="w-full max-w-md">
        <Card className="p-6 sm:p-8 border-[#F0E1E1] shadow-sm">
          <div className="flex items-center gap-3 pb-4 border-b border-[#F0E1E1] mb-6">
            <div className="w-11 h-11 rounded-2xl bg-[#FCEDEC] text-[#A20D38] flex items-center justify-center shrink-0">
              <ShieldCheck className="w-6 h-6" />
            </div>
            <div>
              <h1 className="font-serif text-xl font-bold text-[#30232A]">BandhSetu Dev Console</h1>
              <p className="text-xs text-[#786773]">Internal Platform Monitoring • Mandatory MFA</p>
            </div>
          </div>

          {error && (
            <div className="mb-4 p-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-xs flex items-start gap-2">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}

          {showResendVerification && step === 'credentials' && (
            <div className="mb-4 p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1] space-y-2">
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="w-full"
                isLoading={isResending}
                icon={<RefreshCw className="w-3.5 h-3.5" />}
                onClick={async () => {
                  if (!email.trim()) return;
                  setIsResending(true);
                  try {
                    const res = await api.resendVerificationEmail(email.trim());
                    setResendNotice(res.message);
                  } catch (e: any) {
                    setResendNotice(e?.message || 'Could not resend verification email.');
                  } finally {
                    setIsResending(false);
                  }
                }}
              >
                Resend Verification Email
              </Button>
              {resendNotice && (
                <p className="text-[11px] text-emerald-700">{resendNotice}</p>
              )}
            </div>
          )}

          {step === 'credentials' ? (
            <form onSubmit={handleCredentialsSubmit} className="space-y-4">
              <Input
                label="Platform Email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="owner@bandhsetu.internal"
                leftIcon={<Mail className="w-4 h-4" />}
                required
              />
              <Input
                label="Password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter platform password"
                leftIcon={<Lock className="w-4 h-4" />}
                required
              />
              <Button type="submit" className="w-full" isLoading={isLoading}>
                Continue to MFA Verification
              </Button>
            </form>
          ) : (
            <form onSubmit={handleMfaSubmit} className="space-y-4">
              <div className="p-3 rounded-xl bg-[#FCEDEC]/60 border border-[#F0E1E1] text-xs text-[#30232A]">
                A 6-digit verification code has been sent to <strong>{maskedRecipient}</strong>.
                {devCodeHint && (
                  <p className="mt-1 font-mono text-[#A20D38] font-bold">Dev MFA Code: {devCodeHint}</p>
                )}
              </div>
              <Input
                label="6-Digit MFA Code"
                type="text"
                value={mfaCode}
                onChange={(e) => setMfaCode(e.target.value)}
                placeholder="Enter 6-digit code"
                leftIcon={<KeyRound className="w-4 h-4" />}
                required
              />
              <div className="flex gap-2">
                <Button
                  type="button"
                  variant="outline"
                  className="flex-1"
                  onClick={() => {
                    setStep('credentials');
                    setMfaCode('');
                    setError(null);
                  }}
                >
                  Back
                </Button>
                <Button type="submit" className="flex-1" isLoading={isLoading}>
                  Verify & Enter Console
                </Button>
              </div>
            </form>
          )}
        </Card>
      </div>
    </div>
  );
};
