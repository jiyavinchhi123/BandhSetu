import React, { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { CheckCircle2, AlertCircle, Mail, Loader2, ArrowRight, RefreshCw } from 'lucide-react';
import { Card, Button, Input } from '../components/ui';
import { api } from '../services/api';

export const VerifyEmail: React.FC = () => {
  const [searchParams] = useSearchParams();
  const token = searchParams.get('token') || '';

  const [status, setStatus] = useState<'loading' | 'success' | 'error'>(token ? 'loading' : 'error');
  const [message, setMessage] = useState<string>(
    token ? 'Verifying your email address...' : 'Missing verification token. Please use the link from your email.'
  );
  const [userType, setUserType] = useState<string>('company');

  const [resendEmail, setResendEmail] = useState('');
  const [isResending, setIsResending] = useState(false);
  const [resendNotice, setResendNotice] = useState<string | null>(null);

  useEffect(() => {
    if (!token) return;
    let active = true;
    (async () => {
      try {
        const res = await api.verifyEmail(token);
        if (!active) return;
        setUserType(res.user_type || 'company');
        setMessage(res.message || 'Your email address has been verified successfully.');
        setStatus('success');
      } catch (err: any) {
        if (!active) return;
        setMessage(err?.message || 'Verification link is invalid or has expired.');
        setStatus('error');
      }
    })();
    return () => {
      active = false;
    };
  }, [token]);

  const handleResend = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!resendEmail.trim()) return;
    setIsResending(true);
    setResendNotice(null);
    try {
      const res = await api.resendVerificationEmail(resendEmail.trim());
      setResendNotice(res.message);
    } catch (err: any) {
      setResendNotice(err?.message || 'Could not resend verification email right now.');
    } finally {
      setIsResending(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#FFF9F6] flex flex-col items-center justify-center p-4">
      <div className="w-full max-w-md space-y-4">
        <div className="text-center">
          <img
            src="/bandhsetu-logo.png"
            alt="BandhSetu"
            className="h-14 w-auto mx-auto object-contain mb-2"
          />
        </div>

        <Card className="p-6 sm:p-8 border-[#F0E1E1] shadow-sm space-y-5">
          {status === 'loading' && (
            <div className="py-6 text-center space-y-3">
              <Loader2 className="w-10 h-10 text-[#A20D38] animate-spin mx-auto" />
              <h1 className="font-serif text-xl font-bold text-[#30232A]">Verifying Email Address</h1>
              <p className="text-xs text-[#786773]">{message}</p>
            </div>
          )}

          {status === 'success' && (
            <div className="space-y-4 text-center">
              <div className="w-14 h-14 rounded-2xl bg-emerald-50 text-emerald-600 flex items-center justify-center mx-auto">
                <CheckCircle2 className="w-8 h-8" />
              </div>
              <div className="space-y-1.5">
                <h1 className="font-serif text-xl font-bold text-[#30232A]">Email Verified</h1>
                <p className="text-sm text-[#5A4A52]">{message}</p>
              </div>
              <div className="pt-2 flex flex-col gap-2">
                <Link to={userType === 'platform' ? '/dev-console/login' : '/login'}>
                  <Button className="w-full" icon={<ArrowRight className="w-4 h-4" />}>
                    {userType === 'platform' ? 'Continue to Dev Console Login' : 'Continue to Sign In'}
                  </Button>
                </Link>
              </div>
            </div>
          )}

          {status === 'error' && (
            <div className="space-y-4">
              <div className="text-center space-y-2">
                <div className="w-14 h-14 rounded-2xl bg-rose-50 text-rose-600 flex items-center justify-center mx-auto">
                  <AlertCircle className="w-8 h-8" />
                </div>
                <h1 className="font-serif text-xl font-bold text-[#30232A]">Verification Failed</h1>
                <p className="text-sm text-rose-700">{message}</p>
              </div>

              <form onSubmit={handleResend} className="space-y-3 pt-3 border-t border-[#F0E1E1]">
                <p className="text-xs font-semibold text-[#30232A]">Need a new verification link?</p>
                <Input
                  label="Registered Email Address"
                  type="email"
                  required
                  value={resendEmail}
                  onChange={(e) => setResendEmail(e.target.value)}
                  placeholder="name@company.com"
                  leftIcon={<Mail className="w-4 h-4" />}
                />
                <Button
                  type="submit"
                  variant="outline"
                  className="w-full"
                  isLoading={isResending}
                  icon={<RefreshCw className="w-4 h-4" />}
                >
                  Resend Verification Email
                </Button>
                {resendNotice && (
                  <p className="text-xs text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-xl p-2.5">
                    {resendNotice}
                  </p>
                )}
              </form>

              <div className="text-center pt-1">
                <Link to="/login" className="text-xs font-semibold text-[#A20D38] hover:underline">
                  Back to Login
                </Link>
              </div>
            </div>
          )}
        </Card>
      </div>
    </div>
  );
};
