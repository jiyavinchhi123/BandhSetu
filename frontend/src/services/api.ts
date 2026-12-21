export interface HealthResponse {
  status: 'healthy' | 'degraded' | 'offline';
  project: string;
  version: string;
  environment: string;
  timestamp_ist: string;
  database: {
    connected: boolean;
    dialect: string;
    message: string;
  };
  details?: Record<string, unknown>;
}

export interface UserProfile {
  id: number;
  business_id?: number;
  company_name?: string;
  company_code?: string;
  is_primary_admin?: boolean;
  authorized_by_id?: number | null;
  email: string;
  phone?: string | null;
  full_name: string;
  role: 'admin' | 'manager';
  is_active: boolean;
  is_locked: boolean;
  lock_reason?: string | null;
  access_start_time: string;
  access_end_time: string;
  temporary_extension_until?: string | null;
  last_login_at?: string | null;
  last_login_ip?: string | null;
  created_at: string;
}

export interface ProfileUpdatePayload {
  full_name?: string;
  phone?: string;
  email?: string;
  password?: string;
  old_password?: string;
}

export interface ProfileUpdateResponse {
  user: UserProfile;
  access_token?: string | null;
  message: string;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
  role: 'admin' | 'manager';
  user_id: number;
  full_name: string;
  email: string;
  phone?: string | null;
  business_id?: number;
  company_name?: string;
  company_code?: string;
  is_primary_admin?: boolean;
  access_start_time: string;
  access_end_time: string;
  is_extended: boolean;
  extension_until?: string | null;
  server_time_ist: string;
}

export interface CompanyRegisterPayload {
  company_name: string;
  legal_name?: string;
  full_name: string;
  email: string;
  phone: string;
  password: string;
  city?: string;
  state?: string;
}

export interface CompanyResponse {
  id: number;
  code: string;
  name: string;
  legal_name?: string | null;
  owner_admin_id?: number | null;
  address?: string | null;
  city?: string | null;
  state?: string | null;
  phone?: string | null;
  email?: string | null;
  gst_number?: string | null;
  status: string;
  suspension_reason?: string | null;
  suspended_at?: string | null;
  operating_hours_start?: string;
  operating_hours_end?: string;
  operating_days?: string;
  allow_manager_weekend_access?: boolean;
  is_deleted?: boolean;
  created_at: string;
}

export interface AuditLogItem {
  id: number;
  user_id?: number | null;
  user_email?: string | null;
  user_role?: string | null;
  action: string;
  ip_address?: string | null;
  details?: string | null;
  timestamp_ist: string;
  created_at: string;
}

export interface ForgotPasswordRequestOTPResponse {
  message: string;
  channel: 'email' | 'sms';
  cooldown_seconds: number;
  masked_recipient?: string | null;
  masked_phone?: string | null;
  dev_otp?: string | null;
}

export interface ForgotPasswordVerifyOTPResponse {
  message: string;
  reset_token: string;
}

export interface ForgotPasswordResetPasswordResponse {
  message: string;
}

export interface SMTPConfigResponse {
  is_configured: boolean;
  smtp_host: string;
  smtp_port: number;
  smtp_user?: string | null;
  smtp_from_email?: string | null;
  smtp_from_name: string;
  smtp_tls: boolean;
  masked_user?: string | null;
  message: string;
}

export interface SMTPConfigPayload {
  smtp_user: string;
  smtp_password?: string;
  smtp_from_email?: string;
  smtp_from_name?: string;
  smtp_host?: string;
  smtp_port?: number;
  smtp_tls?: boolean;
  test_connection?: boolean;
}

// --- STEP 3: WORKER & ITEM INTERFACES ---
export interface WorkerItem {
  id: number;
  serial_number: string;
  full_name: string;
  phone: string;
  town: string;
  address?: string | null;
  city?: string;
  village?: string;
  joining_date: string;
  status: string;
  remarks?: string | null;
  pending_pieces: number;
  payable_balance: number;
  total_earned: number;
  created_at: string;
  updated_at: string;
}

export interface ItemCatalogue {
  id: number;
  item_name: string;
  item_code?: string | null;
  item_type?: string | null;
  is_sarkam?: boolean;
  is_choot?: boolean;
  price_per_piece: number;
  description?: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface WorkDistributionItem {
  id: number;
  batch_code: string;
  worker_id: number;
  item_id?: number | null;
  item_name_snapshot: string;
  item_code_snapshot?: string | null;
  rate_per_piece: number;
  knot_style: string;
  quantity_issued: number;
  quantity_returned: number;
  quantity_rejected?: number;
  quantity_pending: number;
  total_gross_wage: number;
  deductions: number;
  bonus: number;
  net_payable: number;
  issue_date: string;
  due_date: string;
  return_date?: string | null;
  status: string;
  qc_remarks?: string | null;
  remarks?: string | null;
  worker_name?: string;
  worker_serial?: string;
  returns?: WorkReturnItem[];
  created_at: string;
}

export interface WorkReturnItem {
  id: number;
  return_code: string;
  distribution_id: number;
  worker_id: number;
  item_id?: number | null;
  item_name_snapshot: string;
  rate_per_piece_snapshot: number;
  quantity_returned: number;
  quantity_rejected: number;
  rejection_reason?: string | null;
  rejection_remarks?: string | null;
  completed_work_value: number;
  return_date: string;
  recorded_by_name?: string | null;
  remarks?: string | null;
  worker_name?: string;
  worker_serial?: string;
  batch_code?: string;
  created_at: string;
}

export interface MaterialTransactionItem {
  id: number;
  transaction_code: string;
  worker_id: number;
  distribution_id?: number | null;
  return_id?: number | null;
  item_name: string;
  item_code?: string | null;
  transaction_date: string;
  transaction_type: string;
  debit_qty: number;
  credit_qty: number;
  rejected_qty: number;
  rate_per_piece: number;
  total_value: number;
  running_balance: number;
  recorded_by_name?: string | null;
  remarks?: string | null;
  is_reversed: boolean;
  reversal_reason?: string | null;
  created_at: string;
}

export interface ItemWisePendingItem {
  item_id?: number | null;
  item_name: string;
  item_code?: string | null;
  total_given: number;
  total_received: number;
  total_rejected: number;
  pending_quantity: number;
  rate_per_piece: number;
  estimated_pending_wage: number;
}

export interface MaterialLedgerSummary {
  worker_id: number;
  worker_name: string;
  worker_serial: string;
  total_given: number;
  total_received: number;
  total_rejected: number;
  remaining_pending: number;
  item_wise_pending: ItemWisePendingItem[];
  transactions: MaterialTransactionItem[];
}

export interface MoneyTransactionItem {
  id: number;
  transaction_code: string;
  worker_id: number;
  distribution_id?: number | null;
  return_id?: number | null;
  payment_record_id?: number | null;
  transaction_date: string;
  transaction_type: string;
  description: string;
  credit_amount: number;
  debit_amount: number;
  running_balance: number;
  payment_mode?: string | null;
  reference_no?: string | null;
  recorded_by_id?: number | null;
  recorded_by_name: string;
  remarks?: string | null;
  is_reversed: boolean;
  reversal_reason?: string | null;
  reversal_ref_code?: string | null;
  reversed_by_id?: number | null;
  reversed_by_name?: string | null;
  reversed_at?: string | null;
  corrected_from_code?: string | null;
  created_at: string;
}

export interface MoneyLedgerSummary {
  worker_id: number;
  worker_name: string;
  worker_serial: string;
  total_earned: number;
  total_advance_taken: number;
  total_payments_made: number;
  remaining_payable: number;
  transactions: MoneyTransactionItem[];
}

export interface MaterialLedgerItem {
  id: number;
  worker_id: number;
  lot_number?: string | null;
  material_type: string;
  issued_qty: number;
  returned_qty: number;
  unit: string;
  issue_date: string;
  return_date?: string | null;
  status: string;
  notes?: string | null;
  created_at: string;
}

export interface PaymentItem {
  id: number;
  worker_id: number;
  distribution_id?: number | null;
  payment_type: string;
  amount: number;
  payment_mode: string;
  reference_no?: string | null;
  disbursed_by_name: string;
  payment_date: string;
  notes?: string | null;
  created_at: string;
}

export interface TimelineItem {
  id: string;
  category: string;
  title: string;
  description: string;
  amount?: number | null;
  quantity?: number | null;
  remaining_quantity?: number | null;
  batch_code?: string | null;
  item_name?: string | null;
  date: string;
  status_badge: string;
}

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL ||
  import.meta.env.VITE_API_URL ||
  'http://localhost:8000/api/v1';

export class ApiClient {
  private baseUrl: string;

  constructor(baseUrl: string = API_BASE_URL) {
    const clean = baseUrl.replace(/\/+$/, '');
    this.baseUrl = clean.endsWith('/api/v1') ? clean : `${clean}/api/v1`;
  }

  private getToken(): string | null {
    return localStorage.getItem('bandhej_auth_token');
  }

  private getAuthHeaders(): HeadersInit {
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
      'Accept': 'application/json',
    };
    const token = this.getToken();
    if (token) {
      headers['Authorization'] = `Bearer ${token}`;
    }
    return headers;
  }

  private async handleResponseError(response: Response, defaultMessage: string): Promise<never> {
    let message = defaultMessage;
    let code = 'ERROR';
    let emergencyContact: string | null = null;
    try {
      const data = await response.json();
      if (typeof data.detail === 'string') {
        message = data.detail;
      } else if (data.detail?.message) {
        message = data.detail.message;
        code = data.detail.code || code;
        emergencyContact = data.detail.emergency_contact || null;
      } else if (Array.isArray(data.detail)) {
        message = data.detail.map((e: any) => `${e.loc?.slice(-1)[0] || 'field'}: ${e.msg}`).join(', ');
      }
    } catch {}

    if (response.status === 401) {
      window.dispatchEvent(new CustomEvent('bandhej:unauthorized', { detail: message }));
    }

    const err = new Error(message);
    (err as any).status = response.status;
    (err as any).code = code;
    (err as any).emergencyContact = emergencyContact;
    throw err;
  }

  async checkHealth(): Promise<HealthResponse> {
    try {
      const response = await fetch(`${this.baseUrl}/health`);
      if (!response.ok) throw new Error(`HTTP Error: ${response.status}`);
      return await response.json();
    } catch (error) {
      return {
        status: 'offline',
        project: 'Bandhej Backend API',
        version: '1.0.0',
        environment: 'offline',
        timestamp_ist: new Date().toLocaleTimeString('en-IN', { timeZone: 'Asia/Kolkata' }),
        database: {
          connected: false,
          dialect: 'none',
          message: error instanceof Error ? error.message : 'Backend unreachable',
        },
      };
    }
  }

  // Auth Endpoints
  async login(identifier: string, password: string, company_name?: string): Promise<LoginResponse> {
    const response = await fetch(`${this.baseUrl}/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ identifier, password, company_name }),
    });

    const data = await response.json();
    if (!response.ok) {
      const errorMsg = data.detail?.message || data.detail || 'Authentication failed';
      const code = data.detail?.code || 'AUTH_ERROR';
      const error = new Error(errorMsg);
      (error as any).code = code;
      (error as any).status = response.status;
      (error as any).emergencyContact = data.detail?.emergency_contact || null;
      throw error;
    }
    return data as LoginResponse;
  }

  async registerCompany(payload: CompanyRegisterPayload): Promise<LoginResponse> {
    const response = await fetch(`${this.baseUrl}/auth/register-company`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });

    const data = await response.json();
    if (!response.ok) {
      const errorMsg = data.detail?.message || data.detail || 'Company registration failed';
      const code = data.detail?.code || 'REGISTER_ERROR';
      const error = new Error(errorMsg);
      (error as any).code = code;
      (error as any).status = response.status;
      (error as any).emergencyContact = data.detail?.emergency_contact || null;
      throw error;
    }
    return data as LoginResponse;
  }

  async verifyEmail(token: string): Promise<{ verified: boolean; message: string; user_type: string }> {
    const response = await fetch(`${this.baseUrl}/auth/verify-email`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token }),
    });
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.detail?.message || data.detail || 'Email verification failed');
    }
    return data;
  }

  async resendVerificationEmail(email: string): Promise<{ message: string }> {
    const response = await fetch(`${this.baseUrl}/auth/resend-verification`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email }),
    });
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.detail?.message || data.detail || 'Failed to resend verification email');
    }
    return data;
  }

  async getMyCompany(): Promise<CompanyResponse> {
    const response = await fetch(`${this.baseUrl}/company/my-company`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) {
      await this.handleResponseError(response, 'Failed to fetch company profile');
    }
    return await response.json();
  }

  async updateMyCompany(payload: Partial<CompanyResponse>): Promise<CompanyResponse> {
    const response = await fetch(`${this.baseUrl}/company/my-company`, {
      method: 'PUT',
      headers: {
        ...this.getAuthHeaders(),
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      await this.handleResponseError(response, 'Failed to update company settings');
    }
    return await response.json();
  }

  async suspendMyCompany(payload: { reason: string; password: string }): Promise<any> {
    const response = await fetch(`${this.baseUrl}/company/my-company/suspend`, {
      method: 'POST',
      headers: {
        ...this.getAuthHeaders(),
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      await this.handleResponseError(response, 'Failed to suspend company operations');
    }
    return await response.json();
  }

  async reactivateMyCompany(payload: { password: string }): Promise<any> {
    const response = await fetch(`${this.baseUrl}/company/my-company/reactivate`, {
      method: 'POST',
      headers: {
        ...this.getAuthHeaders(),
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      await this.handleResponseError(response, 'Failed to reactivate company');
    }
    return await response.json();
  }

  async deleteMyCompany(payload: { confirmation_phrase: string; password: string }): Promise<any> {
    const response = await fetch(`${this.baseUrl}/company/my-company/delete`, {
      method: 'POST',
      headers: {
        ...this.getAuthHeaders(),
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      await this.handleResponseError(response, 'Failed to authorize company deletion');
    }
    return await response.json();
  }

  async getCompanyAdmins(): Promise<UserProfile[]> {
    const response = await fetch(`${this.baseUrl}/company/admins`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) {
      await this.handleResponseError(response, 'Failed to fetch company admins');
    }
    return await response.json();
  }

  async createCompanyAdmin(payload: { email: string; phone?: string; full_name: string; password: string }): Promise<UserProfile> {
    const response = await fetch(`${this.baseUrl}/company/admins`, {
      method: 'POST',
      headers: {
        ...this.getAuthHeaders(),
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      await this.handleResponseError(response, 'Failed to create company admin');
    }
    return await response.json();
  }

  async logout(): Promise<void> {
    try {
      await fetch(`${this.baseUrl}/auth/logout`, {
        method: 'POST',
        headers: this.getAuthHeaders(),
      });
    } catch {
      // Ignore network errors on logout
    }
  }

  async getMe(): Promise<UserProfile> {
    const response = await fetch(`${this.baseUrl}/auth/me`, {
      headers: this.getAuthHeaders(),
    });
    const data = await response.json();
    if (!response.ok) {
      const error = new Error(data.detail?.message || data.detail || 'Session expired');
      (error as any).code = data.detail?.code || 'SESSION_EXPIRED';
      (error as any).status = response.status;
      (error as any).emergencyContact = data.detail?.emergency_contact || null;
      throw error;
    }
    return data as UserProfile;
  }

  async updateProfile(payload: ProfileUpdatePayload): Promise<ProfileUpdateResponse> {
    const response = await fetch(`${this.baseUrl}/auth/me`, {
      method: 'PUT',
      headers: {
        ...this.getAuthHeaders(),
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      await this.handleResponseError(response, 'Failed to update credentials');
    }
    return await response.json();
  }

  // Forgot Password - Email & Mobile OTP Verification (100% Free Lifetime Delivery)
  async requestPasswordResetOTP(identifier: string, channel: 'email' | 'sms' = 'email'): Promise<ForgotPasswordRequestOTPResponse> {
    const response = await fetch(`${this.baseUrl}/auth/forgot-password/request-otp`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ identifier, phone: identifier, channel }),
    });
    const data = await response.json();
    if (!response.ok) {
      const errorMsg = data.detail?.message || data.detail || 'Failed to request OTP';
      throw new Error(errorMsg);
    }
    return data as ForgotPasswordRequestOTPResponse;
  }

  async verifyPasswordResetOTP(identifier: string, otp: string): Promise<ForgotPasswordVerifyOTPResponse> {
    const response = await fetch(`${this.baseUrl}/auth/forgot-password/verify-otp`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ identifier, phone: identifier, otp }),
    });
    const data = await response.json();
    if (!response.ok) {
      const errorMsg = data.detail?.message || data.detail || 'OTP verification failed';
      throw new Error(errorMsg);
    }
    return data as ForgotPasswordVerifyOTPResponse;
  }

  async resetPasswordWithOTP(identifier: string, resetToken: string, newPassword: string): Promise<ForgotPasswordResetPasswordResponse> {
    const response = await fetch(`${this.baseUrl}/auth/forgot-password/reset-password`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ identifier, phone: identifier, reset_token: resetToken, new_password: newPassword }),
    });
    const data = await response.json();
    if (!response.ok) {
      const errorMsg = data.detail?.message || data.detail || 'Failed to reset password';
      throw new Error(errorMsg);
    }
    return data as ForgotPasswordResetPasswordResponse;
  }

  // SMTP Email Configuration (100% Free Lifetime Email OTP Delivery)
  async getSMTPConfig(): Promise<SMTPConfigResponse> {
    const response = await fetch(`${this.baseUrl}/auth/smtp-config`);
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.detail?.message || data.detail || 'Failed to fetch SMTP configuration');
    }
    return data as SMTPConfigResponse;
  }

  async saveSMTPConfig(payload: SMTPConfigPayload): Promise<SMTPConfigResponse> {
    const response = await fetch(`${this.baseUrl}/auth/smtp-config`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.detail?.message || data.detail || 'Failed to verify & save SMTP configuration');
    }
    return data as SMTPConfigResponse;
  }

  // Admin - Manager Controls
  async listManagers(): Promise<UserProfile[]> {
    const response = await fetch(`${this.baseUrl}/managers/`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to list managers');
    return await response.json();
  }

  async createManager(data: any): Promise<UserProfile> {
    const response = await fetch(`${this.baseUrl}/managers/`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
      body: JSON.stringify(data),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to create manager');
    return await response.json();
  }

  async lockManager(managerId: number, reason: string): Promise<UserProfile> {
    const response = await fetch(`${this.baseUrl}/managers/${managerId}/lock`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
      body: JSON.stringify({ reason }),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to lock manager');
    return await response.json();
  }

  async unlockManager(managerId: number): Promise<UserProfile> {
    const response = await fetch(`${this.baseUrl}/managers/${managerId}/unlock`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to unlock manager');
    return await response.json();
  }

  async toggleManagerActive(managerId: number): Promise<UserProfile> {
    const response = await fetch(`${this.baseUrl}/managers/${managerId}/toggle-active`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to toggle manager state');
    return await response.json();
  }

  async updateManagerTiming(managerId: number, access_start_time: string, access_end_time: string): Promise<UserProfile> {
    const response = await fetch(`${this.baseUrl}/managers/${managerId}/timing`, {
      method: 'PUT',
      headers: this.getAuthHeaders(),
      body: JSON.stringify({ access_start_time, access_end_time }),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to update access timing');
    return await response.json();
  }

  async extendManagerHours(managerId: number, extend_minutes: number, reason?: string): Promise<UserProfile> {
    const response = await fetch(`${this.baseUrl}/managers/${managerId}/extend-hours`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
      body: JSON.stringify({ extend_minutes, reason: reason || 'Overtime business demand' }),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to extend hours');
    return await response.json();
  }

  async getAuditLogs(limit = 40): Promise<AuditLogItem[]> {
    const response = await fetch(`${this.baseUrl}/managers/audit-logs/all?limit=${limit}`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to fetch audit logs');
    return await response.json();
  }

  async registerManager(data: {
    company_name: string;
    full_name: string;
    phone: string;
    email: string;
    password: string;
  }): Promise<UserProfile> {
    const response = await fetch(`${this.baseUrl}/auth/register`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
    if (!response.ok) await this.handleResponseError(response, 'Registration failed');
    return await response.json();
  }

  async approveManager(managerId: number): Promise<UserProfile> {
    const response = await fetch(`${this.baseUrl}/managers/${managerId}/approve`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to approve manager');
    return await response.json();
  }

  async deleteManager(managerId: number): Promise<{ message: string }> {
    const response = await fetch(`${this.baseUrl}/managers/${managerId}`, {
      method: 'DELETE',
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to delete manager');
    return await response.json();
  }

  // ==========================================
  // --- STEP 3: WORKER MANAGEMENT METHODS ---
  // ==========================================

  async getWorkers(params?: {
    q?: string;
    status?: string;
    city?: string;
    village?: string;
    limit?: number;
    offset?: number;
  }): Promise<WorkerItem[]> {
    const query = new URLSearchParams();
    if (params?.q) query.set('q', params.q);
    if (params?.status) query.set('status', params.status);
    if (params?.city) query.set('city', params.city);
    if (params?.village) query.set('village', params.village);
    if (params?.limit) query.set('limit', String(params.limit));
    if (params?.offset) query.set('offset', String(params.offset));

    const response = await fetch(`${this.baseUrl}/workers/?${query.toString()}`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) throw new Error('Failed to load workers directory');
    return await response.json();
  }

  async createWorker(data: {
    full_name: string;
    phone: string;
    town?: string;
    address?: string;
    city?: string;
    village?: string;
    joining_date?: string;
    status?: string;
    remarks?: string;
  }): Promise<WorkerItem> {
    const response = await fetch(`${this.baseUrl}/workers/`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
      body: JSON.stringify(data),
    });
    if (!response.ok) {
      let message = 'Failed to register artisan';
      try {
        const err = await response.json();
        if (typeof err.detail === 'string') {
          message = err.detail;
        } else if (Array.isArray(err.detail)) {
          message = err.detail.map((e: any) => `${e.loc?.slice(-1)[0] || 'field'}: ${e.msg}`).join(', ');
        }
      } catch {}
      throw new Error(message);
    }
    return await response.json();
  }

  async getWorker(workerId: number): Promise<WorkerItem> {
    const response = await fetch(`${this.baseUrl}/workers/${workerId}`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) throw new Error('Worker profile not found');
    return await response.json();
  }

  async updateWorker(workerId: number, data: Partial<WorkerItem>): Promise<WorkerItem> {
    const response = await fetch(`${this.baseUrl}/workers/${workerId}`, {
      method: 'PUT',
      headers: this.getAuthHeaders(),
      body: JSON.stringify(data),
    });
    if (!response.ok) throw new Error('Failed to update worker details');
    return await response.json();
  }

  async getWorkerMaterialLedger(workerId: number): Promise<MaterialLedgerItem[]> {
    const response = await fetch(`${this.baseUrl}/workers/${workerId}/material-ledger`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) throw new Error('Failed to load material ledger');
    return await response.json();
  }

  async getWorkerWorkDistribution(workerId: number): Promise<WorkDistributionItem[]> {
    const response = await fetch(`${this.baseUrl}/workers/${workerId}/work-distribution`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) throw new Error('Failed to load work distribution');
    return await response.json();
  }

  async getWorkerReturns(workerId: number): Promise<WorkDistributionItem[]> {
    const response = await fetch(`${this.baseUrl}/workers/${workerId}/returns`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) throw new Error('Failed to load returns');
    return await response.json();
  }

  async getWorkerEarnings(workerId: number): Promise<WorkDistributionItem[]> {
    const response = await fetch(`${this.baseUrl}/workers/${workerId}/earnings`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) throw new Error('Failed to load earnings ledger');
    return await response.json();
  }

  async getWorkerPayments(workerId: number): Promise<PaymentItem[]> {
    const response = await fetch(`${this.baseUrl}/workers/${workerId}/payments`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) throw new Error('Failed to load payment records');
    return await response.json();
  }

  async getWorkerTimeline(workerId: number): Promise<TimelineItem[]> {
    const response = await fetch(`${this.baseUrl}/workers/${workerId}/transactions`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) throw new Error('Failed to load timeline history');
    return await response.json();
  }

  async distributeWork(workerId: number, data: {
    item_id: number;
    knot_style: string;
    quantity_issued: number;
    due_date: string;
    bonus?: number;
    deductions?: number;
    remarks?: string;
  }): Promise<WorkDistributionItem> {
    const response = await fetch(`${this.baseUrl}/workers/${workerId}/distribute`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
      body: JSON.stringify(data),
    });
    if (!response.ok) {
      const err = await response.json();
      throw new Error(err.detail || 'Failed to issue work batch');
    }
    return await response.json();
  }

  async recordPayment(workerId: number, data: {
    payment_type: string;
    amount: number;
    payment_mode: string;
    reference_no?: string;
    notes?: string;
  }): Promise<PaymentItem> {
    const response = await fetch(`${this.baseUrl}/workers/${workerId}/payment`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
      body: JSON.stringify(data),
    });
    if (!response.ok) {
      const err = await response.json();
      throw new Error(err.detail || 'Failed to record payment');
    }
    return await response.json();
  }

  // ==========================================
  // --- STEP 3: ITEM & PRICE MANAGEMENT ---
  // ==========================================

  async getItems(params?: { q?: string; active_only?: boolean }): Promise<ItemCatalogue[]> {
    const query = new URLSearchParams();
    if (params?.q) query.set('q', params.q);
    if (params?.active_only !== undefined) query.set('active_only', String(params.active_only));

    const response = await fetch(`${this.baseUrl}/items/?${query.toString()}`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) throw new Error('Failed to load items catalogue');
    return await response.json();
  }

  async createItem(data: {
    item_name: string;
    item_code?: string;
    item_type?: string;
    is_sarkam?: boolean;
    is_choot?: boolean;
    price_per_piece: number;
    description?: string;
    is_active?: boolean;
  }): Promise<ItemCatalogue> {
    const response = await fetch(`${this.baseUrl}/items/`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
      body: JSON.stringify(data),
    });
    if (!response.ok) {
      const err = await response.json();
      throw new Error(err.detail || 'Failed to create item');
    }
    return await response.json();
  }

  async updateItem(itemId: number, data: Partial<ItemCatalogue>): Promise<ItemCatalogue> {
    const response = await fetch(`${this.baseUrl}/items/${itemId}`, {
      method: 'PUT',
      headers: this.getAuthHeaders(),
      body: JSON.stringify(data),
    });
    if (!response.ok) {
      const err = await response.json();
      throw new Error(err.detail || 'Failed to update item catalogue');
    }
    return await response.json();
  }

  async toggleItemStatus(itemId: number): Promise<ItemCatalogue> {
    const response = await fetch(`${this.baseUrl}/items/${itemId}/toggle-status`, {
      method: 'PATCH',
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) throw new Error('Failed to toggle item status');
    return await response.json();
  }

  // ==========================================
  // --- STEP 4: WORK DISTRIBUTION & LEDGER ---
  // ==========================================

  async giveWork(data: {
    worker_id: number;
    item_id: number;
    quantity_issued: number;
    knot_style?: string;
    issue_date?: string;
    due_date?: string;
    deductions?: number;
    bonus?: number;
    remarks?: string;
  }): Promise<WorkDistributionItem> {
    const response = await fetch(`${this.baseUrl}/distributions/give-work`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
      body: JSON.stringify(data),
    });
    if (!response.ok) {
      const err = await response.json();
      throw new Error(err.detail || 'Failed to issue work distribution');
    }
    return await response.json();
  }

  async receiveWork(data: {
    distribution_id: number;
    quantity_returned?: number;
    quantity_rejected?: number;
    rejection_reason?: string;
    rejection_remarks?: string;
    return_date?: string;
    remarks?: string;
  }): Promise<WorkReturnItem> {
    const response = await fetch(`${this.baseUrl}/distributions/receive-work`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
      body: JSON.stringify(data),
    });
    if (!response.ok) {
      const err = await response.json();
      throw new Error(err.detail || 'Failed to record work return');
    }
    return await response.json();
  }

  async getPendingDistributions(workerId?: number): Promise<WorkDistributionItem[]> {
    const query = new URLSearchParams();
    if (workerId) query.set('worker_id', String(workerId));

    const response = await fetch(`${this.baseUrl}/distributions/pending?${query.toString()}`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) throw new Error('Failed to fetch pending distributions');
    return await response.json();
  }

  async getAllDistributions(params?: {
    worker_id?: number;
    status?: string;
    q?: string;
  }): Promise<WorkDistributionItem[]> {
    const query = new URLSearchParams();
    if (params?.worker_id) query.set('worker_id', String(params.worker_id));
    if (params?.status) query.set('status', params.status);
    if (params?.q) query.set('q', params.q);

    const response = await fetch(`${this.baseUrl}/distributions/?${query.toString()}`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) throw new Error('Failed to load distributions');
    return await response.json();
  }

  async getMaterialDebitCreditLedger(workerId: number): Promise<MaterialLedgerSummary> {
    const response = await fetch(`${this.baseUrl}/distributions/ledger/${workerId}`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) throw new Error('Failed to load material debit-credit ledger');
    return await response.json();
  }

  async reverseMaterialTransaction(
    txnId: number,
    data: { reason: string; notes?: string }
  ): Promise<MaterialTransactionItem> {
    const response = await fetch(`${this.baseUrl}/distributions/transactions/${txnId}/reverse`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
      body: JSON.stringify(data),
    });
    if (!response.ok) {
      const err = await response.json();
      throw new Error(err.detail || 'Failed to reverse transaction');
    }
    return await response.json();
  }

  // ==========================================
  // --- STEP 5: WAGES, PAYMENTS & MONEY LEDGER ---
  // ==========================================

  async recordAdvance(data: {
    worker_id: number;
    amount: number;
    payment_mode?: string;
    reference_no?: string;
    payment_date?: string;
    remarks?: string;
  }): Promise<MoneyTransactionItem> {
    const response = await fetch(`${this.baseUrl}/payments/advance`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
      body: JSON.stringify(data),
    });
    if (!response.ok) {
      const err = await response.json();
      throw new Error(err.detail || 'Failed to record advance');
    }
    return await response.json();
  }

  async recordPayout(data: {
    worker_id: number;
    amount: number;
    payment_mode?: string;
    reference_no?: string;
    payment_date?: string;
    is_full_settlement?: boolean;
    remarks?: string;
  }): Promise<MoneyTransactionItem> {
    const response = await fetch(`${this.baseUrl}/payments/payout`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
      body: JSON.stringify(data),
    });
    if (!response.ok) {
      const err = await response.json();
      throw new Error(err.detail || 'Failed to record wage payout');
    }
    return await response.json();
  }

  async getMoneyLedger(
    workerId: number,
    params?: { start_date?: string; end_date?: string }
  ): Promise<MoneyLedgerSummary> {
    const query = new URLSearchParams();
    if (params?.start_date) query.set('start_date', params.start_date);
    if (params?.end_date) query.set('end_date', params.end_date);

    const response = await fetch(`${this.baseUrl}/payments/ledger/${workerId}?${query.toString()}`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) throw new Error('Failed to load money debit-credit ledger');
    return await response.json();
  }

  async reverseMoneyTransaction(
    txnId: number,
    data: { reason: string }
  ): Promise<MoneyTransactionItem> {
    const response = await fetch(`${this.baseUrl}/payments/transactions/${txnId}/reverse`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
      body: JSON.stringify(data),
    });
    if (!response.ok) {
      const err = await response.json();
      throw new Error(err.detail || 'Failed to reverse financial transaction');
    }
    return await response.json();
  }

  async correctMoneyTransaction(
    txnId: number,
    data: {
      reason: string;
      corrected_amount: number;
      payment_mode?: string;
      reference_no?: string;
      remarks?: string;
    }
  ): Promise<MoneyTransactionItem> {
    const response = await fetch(`${this.baseUrl}/payments/transactions/${txnId}/correct`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
      body: JSON.stringify(data),
    });
    if (!response.ok) {
      const err = await response.json();
      throw new Error(err.detail || 'Failed to post correction entry');
    }
    return await response.json();
  }

  getStatementCsvUrl(workerId: number): string {
    return `${this.baseUrl}/payments/statement/${workerId}/csv`;
  }

  // --- STEP 6: ANALYTICS & REPORTING METHODS ---
  async getDashboardMetrics(): Promise<DashboardMetricsResponse> {
    const response = await fetch(`${this.baseUrl}/analytics/dashboard`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) {
      throw new Error('Failed to load dashboard metrics');
    }
    return await response.json();
  }

  async getReportData(params: ReportFilterParams): Promise<ReportResponse> {
    const query = new URLSearchParams();
    query.set('report_type', params.report_type);
    if (params.date_preset) query.set('date_preset', params.date_preset);
    if (params.start_date) query.set('start_date', params.start_date);
    if (params.end_date) query.set('end_date', params.end_date);
    if (params.worker_id) query.set('worker_id', String(params.worker_id));
    if (params.item_id) query.set('item_id', String(params.item_id));
    if (params.search_query) query.set('search_query', params.search_query);

    const response = await fetch(`${this.baseUrl}/analytics/reports?${query.toString()}`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) {
      throw new Error('Failed to load report data');
    }
    return await response.json();
  }

  getReportCsvUrl(params: ReportFilterParams): string {
    const query = new URLSearchParams();
    query.set('report_type', params.report_type);
    if (params.date_preset) query.set('date_preset', params.date_preset);
    if (params.start_date) query.set('start_date', params.start_date);
    if (params.end_date) query.set('end_date', params.end_date);
    if (params.worker_id) query.set('worker_id', String(params.worker_id));
    if (params.item_id) query.set('item_id', String(params.item_id));
    if (params.search_query) query.set('search_query', params.search_query);

    return `${this.baseUrl}/analytics/reports/csv?${query.toString()}`;
  }

  async getPendingWorkReport(params: PendingWorkFilterParams = {}): Promise<PendingWorkReportResponse> {
    const query = new URLSearchParams();
    if (params.date_preset) query.set('date_preset', params.date_preset);
    if (params.start_date) query.set('start_date', params.start_date);
    if (params.end_date) query.set('end_date', params.end_date);
    if (params.q) query.set('q', params.q);
    if (params.town) query.set('town', params.town);
    if (params.item_name) query.set('item_name', params.item_name);

    const response = await fetch(`${this.baseUrl}/analytics/pending-work-report?${query.toString()}`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) {
      throw new Error('Failed to load artisan pending work report');
    }
    return await response.json();
  }

  getPendingWorkReportCsvUrl(params: PendingWorkFilterParams = {}): string {
    const query = new URLSearchParams();
    if (params.date_preset) query.set('date_preset', params.date_preset);
    if (params.start_date) query.set('start_date', params.start_date);
    if (params.end_date) query.set('end_date', params.end_date);
    if (params.q) query.set('q', params.q);
    if (params.town) query.set('town', params.town);
    if (params.item_name) query.set('item_name', params.item_name);

    const token = localStorage.getItem('token');
    if (token) query.set('token', token);

    return `${this.baseUrl}/analytics/pending-work-report/csv?${query.toString()}`;
  }

  async downloadPendingWorkReportCsv(params: PendingWorkFilterParams = {}): Promise<void> {
    const query = new URLSearchParams();
    if (params.date_preset) query.set('date_preset', params.date_preset);
    if (params.start_date) query.set('start_date', params.start_date);
    if (params.end_date) query.set('end_date', params.end_date);
    if (params.q) query.set('q', params.q);
    if (params.town) query.set('town', params.town);
    if (params.item_name) query.set('item_name', params.item_name);

    const response = await fetch(`${this.baseUrl}/analytics/pending-work-report/csv?${query.toString()}`, {
      headers: this.getAuthHeaders(),
    });

    if (!response.ok) {
      throw new Error(`CSV download failed with status ${response.status}`);
    }

    const blob = await response.blob();
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    const todayStr = new Date().toISOString().split('T')[0].replace(/-/g, '');
    a.download = `bandhsetu_pending_work_${todayStr}.csv`;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => {
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);
    }, 100);
  }

  // ==========================================
  // --- USER PROTECTION: SESSIONS, INVITES & ALERTS ---
  // ==========================================

  async getActiveSessions(): Promise<UserSessionItem[]> {
    const response = await fetch(`${this.baseUrl}/auth/sessions`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to load active sessions');
    return await response.json();
  }

  async revokeSession(sessionId: string): Promise<{ message: string; revoked_count: number }> {
    const response = await fetch(`${this.baseUrl}/auth/sessions/${encodeURIComponent(sessionId)}`, {
      method: 'DELETE',
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to revoke session');
    return await response.json();
  }

  async revokeOtherSessions(): Promise<{ message: string; revoked_count: number }> {
    const response = await fetch(`${this.baseUrl}/auth/sessions/revoke-others`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to revoke other sessions');
    return await response.json();
  }

  async getSecurityAlerts(limit = 20): Promise<SecurityAlertItem[]> {
    const response = await fetch(`${this.baseUrl}/auth/security-alerts?limit=${limit}`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to load security alerts');
    return await response.json();
  }

  async createInvitation(data: {
    full_name: string;
    email?: string;
    phone?: string;
    role: 'manager' | 'admin';
    access_start_time?: string;
    access_end_time?: string;
    expires_in_hours?: number;
  }): Promise<UserInvitationItem> {
    const response = await fetch(`${this.baseUrl}/auth/invitations`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
      body: JSON.stringify(data),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to create invitation');
    return await response.json();
  }

  async listInvitations(): Promise<UserInvitationItem[]> {
    const response = await fetch(`${this.baseUrl}/auth/invitations`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to load invitations');
    return await response.json();
  }

  async revokeInvitation(inviteId: number): Promise<UserInvitationItem> {
    const response = await fetch(`${this.baseUrl}/auth/invitations/${inviteId}/revoke`, {
      method: 'POST',
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to revoke invitation');
    return await response.json();
  }

  async requestContactVerificationOtp(identifier: string, channel?: 'email' | 'sms'): Promise<any> {
    const response = await fetch(`${this.baseUrl}/auth/verify-contact/request-otp`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ identifier, channel }),
    });
    if (!response.ok) await this.handleResponseError(response, 'Failed to send verification OTP');
    return await response.json();
  }

  async confirmContactVerificationOtp(identifier: string, otp: string): Promise<any> {
    const response = await fetch(`${this.baseUrl}/auth/verify-contact/confirm`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ identifier, otp }),
    });
    if (!response.ok) await this.handleResponseError(response, 'OTP verification failed');
    return await response.json();
  }

  // ==========================================
  // --- PLATFORM & DEVELOPER CONSOLE API ---
  // ==========================================

  private getPlatformHeaders(): HeadersInit {
    const token = localStorage.getItem('bandhsetu_platform_token');
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    if (token) headers['Authorization'] = `Bearer ${token}`;
    return headers;
  }

  private async platformFetch<T>(path: string, options: RequestInit = {}): Promise<T> {
    const response = await fetch(`${this.baseUrl}${path}`, {
      ...options,
      headers: { ...this.getPlatformHeaders(), ...(options.headers || {}) },
    });
    if (response.status === 401) {
      localStorage.removeItem('bandhsetu_platform_token');
      window.dispatchEvent(new CustomEvent('bandhsetu:platform_unauthorized'));
      const errData = await response.json().catch(() => ({}));
      throw new Error(errData.detail || 'Platform session expired.');
    }
    if (!response.ok) await this.handleResponseError(response, 'Platform request failed');
    return await response.json();
  }

  async platformLogin(email: string, password: string): Promise<PlatformMfaChallenge> {
    const response = await fetch(`${this.baseUrl}/platform/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, password }),
    });
    if (!response.ok) await this.handleResponseError(response, 'Platform login failed');
    return await response.json();
  }

  async platformVerifyMfa(challenge_token: string, code: string): Promise<PlatformTokenResponse> {
    const response = await fetch(`${this.baseUrl}/platform/auth/verify-mfa`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ challenge_token, code }),
    });
    if (!response.ok) await this.handleResponseError(response, 'MFA verification failed');
    return await response.json();
  }

  async getPlatformMe(): Promise<PlatformUserProfile> {
    return await this.platformFetch<PlatformUserProfile>('/platform/auth/me');
  }

  async platformLogout(): Promise<void> {
    try {
      await this.platformFetch('/platform/auth/logout', { method: 'POST' });
    } catch {
      // Ignore network errors on logout
    } finally {
      localStorage.removeItem('bandhsetu_platform_token');
    }
  }

  async getPlatformOverview(): Promise<PlatformOverviewData> {
    return await this.platformFetch<PlatformOverviewData>('/platform/telemetry/overview');
  }

  async getPlatformHealth(): Promise<PlatformSystemHealthData> {
    return await this.platformFetch<PlatformSystemHealthData>('/platform/telemetry/health');
  }

  async getPlatformPerformance(range: '1h' | '24h' | '7d' | '30d' = '24h'): Promise<PlatformPerformanceData> {
    return await this.platformFetch<PlatformPerformanceData>(`/platform/telemetry/performance?range=${range}`);
  }

  async getPlatformErrors(): Promise<PlatformErrorsData> {
    return await this.platformFetch<PlatformErrorsData>('/platform/telemetry/errors');
  }

  async getPlatformAlerts(): Promise<PlatformAlertsData> {
    return await this.platformFetch<PlatformAlertsData>('/platform/telemetry/alerts');
  }

  async getPlatformUsage(): Promise<PlatformUsageData> {
    return await this.platformFetch<PlatformUsageData>('/platform/telemetry/usage');
  }

  async getPlatformCompanyMetadata(): Promise<PlatformCompanyMetadataItem[]> {
    return await this.platformFetch<PlatformCompanyMetadataItem[]>('/platform/companies/metadata');
  }

  async getPlatformAuditLogs(limit = 50): Promise<PlatformAuditLogItem[]> {
    return await this.platformFetch<PlatformAuditLogItem[]>(`/platform/audit-logs?limit=${limit}`);
  }

  async acknowledgePlatformAlert(alertId: number): Promise<{ id: number; status: string; acknowledged_at_ist: string }> {
    return await this.platformFetch(`/platform/alerts/${alertId}/acknowledge`, { method: 'POST' });
  }

  async resolvePlatformAlert(alertId: number, resolution_note?: string): Promise<{ id: number; status: string; resolved_at_ist: string }> {
    return await this.platformFetch(`/platform/alerts/${alertId}/resolve`, {
      method: 'POST',
      body: JSON.stringify({ resolution_note }),
    });
  }

  async getPlatformAlertRules(): Promise<AlertRuleConfigItem[]> {
    return await this.platformFetch<AlertRuleConfigItem[]>('/platform/alert-rules');
  }

  async updatePlatformAlertRule(
    ruleKey: string,
    payload: Partial<Pick<AlertRuleConfigItem, 'enabled' | 'severity' | 'threshold_value' | 'evaluation_window_minutes' | 'min_sample_count' | 'consecutive_failures_required' | 'cooldown_minutes'>>
  ): Promise<AlertRuleConfigItem> {
    return await this.platformFetch<AlertRuleConfigItem>(`/platform/alert-rules/${ruleKey}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  }

  async getPlatformIncidents(): Promise<PlatformIncidentItem[]> {
    return await this.platformFetch<PlatformIncidentItem[]>('/platform/incidents');
  }

  async createPlatformIncident(payload: {
    title: string;
    severity: 'WARNING' | 'CRITICAL';
    source_alert_id?: number;
    assigned_to_id?: number;
    root_cause?: string;
  }): Promise<PlatformIncidentItem> {
    return await this.platformFetch<PlatformIncidentItem>('/platform/incidents', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  }

  async getPlatformIncidentDetail(incidentId: number): Promise<PlatformIncidentDetail> {
    return await this.platformFetch<PlatformIncidentDetail>(`/platform/incidents/${incidentId}`);
  }

  async updatePlatformIncident(
    incidentId: number,
    payload: {
      status?: 'Open' | 'Investigating' | 'Mitigated' | 'Resolved';
      assigned_to_id?: number;
      root_cause?: string;
      resolution_summary?: string;
    }
  ): Promise<PlatformIncidentItem> {
    return await this.platformFetch<PlatformIncidentItem>(`/platform/incidents/${incidentId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  }

  async addPlatformIncidentNote(incidentId: number, note: string): Promise<{ id: number; author_name: string; note: string; created_at_ist: string }> {
    return await this.platformFetch(`/platform/incidents/${incidentId}/notes`, {
      method: 'POST',
      body: JSON.stringify({ note }),
    });
  }

  async getPlatformNotifications(): Promise<PlatformNotificationItem[]> {
    return await this.platformFetch<PlatformNotificationItem[]>('/platform/notifications');
  }

  async getPlatformNotificationSettings(): Promise<PlatformNotificationSettingsResponse> {
    return await this.platformFetch<PlatformNotificationSettingsResponse>('/platform/notifications/settings');
  }

  async updatePlatformNotificationSettings(
    payload: Partial<Pick<PlatformNotificationSettingsResponse['settings'], 'email_enabled' | 'notify_on_recovery' | 'external_monitor_enabled'>>
  ): Promise<{ message: string }> {
    return await this.platformFetch('/platform/notifications/settings', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  }

  async sendPlatformTestEmail(to_email?: string): Promise<{ status: string; recipient_masked: string }> {
    return await this.platformFetch('/platform/notifications/test', {
      method: 'POST',
      body: JSON.stringify(to_email ? { to_email } : {}),
    });
  }

  async retryPlatformNotification(notificationId: number): Promise<{ id: number; delivery_status: string }> {
    return await this.platformFetch(`/platform/notifications/${notificationId}/retry`, {
      method: 'POST',
    });
  }

  async getPlatformSaasOverview(): Promise<PlatformSaasOverviewData> {
    return await this.platformFetch<PlatformSaasOverviewData>('/platform/telemetry/saas-overview');
  }

  async getPlatformCompanyDirectory(params: {
    search?: string;
    status?: 'Active' | 'ACTIVE' | 'Suspended' | 'SUSPENDED' | 'PENDING_REVIEW' | 'REJECTED' | '';
    date_from?: string;
    date_to?: string;
    page?: number;
    page_size?: number;
  }): Promise<PaginatedResponse<PlatformCompanyDirectoryItem>> {
    const qs = new URLSearchParams();
    if (params.search) qs.set('search', params.search);
    if (params.status) qs.set('status', params.status);
    if (params.date_from) qs.set('date_from', params.date_from);
    if (params.date_to) qs.set('date_to', params.date_to);
    qs.set('page', String(params.page || 1));
    qs.set('page_size', String(params.page_size || 20));
    return await this.platformFetch<PaginatedResponse<PlatformCompanyDirectoryItem>>(
      `/platform/companies/directory?${qs.toString()}`
    );
  }

  async getPlatformCompanyByCode(companyCode: string): Promise<PlatformCompanyDirectoryItem> {
    return await this.platformFetch<PlatformCompanyDirectoryItem>(
      `/platform/companies/by-code/${encodeURIComponent(companyCode)}`
    );
  }

  async approvePlatformCompany(
    companyId: number,
    confirm_password: string,
    reason?: string
  ): Promise<{ id: number; code: string; name: string; status: string }> {
    return await this.platformFetch(`/platform/companies/${companyId}/approve`, {
      method: 'POST',
      body: JSON.stringify({ confirm_password, reason }),
    });
  }

  async rejectPlatformCompany(
    companyId: number,
    reason: string,
    confirm_password: string
  ): Promise<{ id: number; code: string; name: string; status: string; rejection_reason?: string }> {
    return await this.platformFetch(`/platform/companies/${companyId}/reject`, {
      method: 'POST',
      body: JSON.stringify({ reason, confirm_password }),
    });
  }

  async suspendPlatformCompany(
    companyId: number,
    reason: string,
    confirm_password: string
  ): Promise<{ id: number; code: string; name: string; status: string; suspension_reason?: string }> {
    return await this.platformFetch(`/platform/companies/${companyId}/suspend`, {
      method: 'POST',
      body: JSON.stringify({ reason, confirm_password }),
    });
  }

  async reactivatePlatformCompany(
    companyId: number,
    reason: string,
    confirm_password: string
  ): Promise<{ id: number; code: string; name: string; status: string }> {
    return await this.platformFetch(`/platform/companies/${companyId}/reactivate`, {
      method: 'POST',
      body: JSON.stringify({ reason, confirm_password }),
    });
  }

  async getPlatformPermissionCatalog(): Promise<PlatformPermissionCatalogItem[]> {
    return await this.platformFetch<PlatformPermissionCatalogItem[]>('/platform/permissions/catalog');
  }

  async getPlatformUsers(): Promise<PlatformUserProfile[]> {
    return await this.platformFetch<PlatformUserProfile[]>('/platform/users');
  }

  async createPlatformInvitation(payload: {
    email: string;
    full_name: string;
    role?: string;
    permissions: string[];
  }): Promise<{ id: number; email: string; dev_invite_token?: string | null }> {
    return await this.platformFetch('/platform/invitations', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  }

  async updatePlatformUser(
    userId: number,
    payload: {
      role?: string;
      permissions?: string[];
      is_active?: boolean;
      is_locked?: boolean;
      lock_reason?: string;
      confirm_password?: string;
    }
  ): Promise<PlatformUserProfile> {
    return await this.platformFetch<PlatformUserProfile>(`/platform/users/${userId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  }

  async getPlatformUserSessions(userId: number): Promise<PlatformSessionItem[]> {
    return await this.platformFetch<PlatformSessionItem[]>(`/platform/users/${userId}/sessions`);
  }

  async revokePlatformSession(sessionId: string): Promise<{ message: string; session_id: string }> {
    return await this.platformFetch(`/platform/sessions/${sessionId}/revoke`, { method: 'POST' });
  }

  async searchPlatformAuditLogs(params: {
    actor?: string;
    action?: string;
    target?: string;
    result?: 'Success' | 'Blocked' | '';
    audit_ref?: string;
    page?: number;
    page_size?: number;
  }): Promise<PaginatedResponse<PlatformAuditLogItem>> {
    const qs = new URLSearchParams();
    if (params.actor) qs.set('actor', params.actor);
    if (params.action) qs.set('action', params.action);
    if (params.target) qs.set('target', params.target);
    if (params.result) qs.set('result', params.result);
    if (params.audit_ref) qs.set('audit_ref', params.audit_ref);
    qs.set('page', String(params.page || 1));
    qs.set('page_size', String(params.page_size || 25));
    return await this.platformFetch<PaginatedResponse<PlatformAuditLogItem>>(
      `/platform/audit-logs?${qs.toString()}`
    );
  }
}

export interface PlatformUserProfile {
  id: number;
  email: string;
  full_name: string;
  role: 'PLATFORM_OWNER' | 'PLATFORM_DEVELOPER';
  permissions: string[];
  is_active: boolean;
  is_locked: boolean;
  last_login_at?: string | null;
  last_login_ip?: string | null;
  created_at: string;
}

export interface PlatformMfaChallenge {
  mfa_required: boolean;
  challenge_token: string;
  masked_recipient: string;
  expires_in_seconds: number;
  message: string;
  dev_mfa_code?: string | null;
}

export interface PlatformTokenResponse {
  access_token: string;
  token_type: string;
  scope: string;
  user: PlatformUserProfile;
}

export interface PlatformOverviewData {
  system_status: string;
  api_availability_pct?: number | null;
  avg_response_time_ms?: number | null;
  error_count: number;
  active_platform_users: number;
  active_companies: number;
  recent_critical_alerts: { severity: string; title: string; timestamp_ist: string }[];
  timestamp_ist: string;
}

export interface PlatformSystemHealthData {
  backend_status: string;
  database_connected: boolean;
  database_latency_ms: number;
  server_uptime_seconds?: number | null;
  last_successful_health_check_ist?: string | null;
  backup_status?: string | null;
  recent_incidents: { severity: string; service: string; message: string; timestamp_ist: string }[];
  internal_checks_last_24h?: {
    total: number;
    healthy: number;
    failed: number;
    internal_availability_pct?: number | null;
  };
  external_monitor_configured?: boolean;
  monitoring_note?: string;
}

export interface PlatformPerformanceData {
  range?: '1h' | '24h' | '7d' | '30d';
  request_count: number;
  avg_response_time_ms?: number | null;
  p95_response_time_ms?: number | null;
  error_rate_pct?: number | null;
  total_4xx?: number;
  total_5xx?: number;
  status_distribution: Record<string, number>;
  slow_endpoints: { endpoint: string; request_count: number; avg_ms: number; max_ms: number; error_count: number }[];
  time_series?: {
    bucket_start_ist: string;
    request_count: number;
    avg_latency_ms: number;
    errors_4xx: number;
    errors_5xx: number;
  }[];
}

export interface PlatformErrorsData {
  total_5xx: number;
  total_4xx: number;
  errors: {
    fingerprint?: string;
    error_type?: string;
    request_id: string;
    trace_id?: string;
    occurrence_count?: number;
    severity: string;
    endpoint: string;
    status_code: number;
    timestamp_ist: string;
    first_seen_ist?: string;
    last_seen_ist?: string;
    summary: string;
  }[];
}

export interface PlatformAlertItem {
  id: number;
  alert_key: string;
  severity: string;
  status: string;
  title: string;
  message: string;
  metric_value?: number | null;
  threshold_value?: number | null;
  occurrence_count?: number;
  reopened_count?: number;
  acknowledged_by?: string | null;
  acknowledged_at_ist?: string | null;
  resolution_note?: string | null;
  related_trace_id?: string | null;
  related_error_fingerprint?: string | null;
  triggered_at_ist: string;
  last_seen_at_ist: string;
  resolved_at_ist?: string | null;
}

export interface PlatformAlertsData {
  active_alerts: PlatformAlertItem[];
  resolved_alerts: PlatformAlertItem[];
}

export interface AlertRuleConfigItem {
  rule_key: string;
  display_name: string;
  description: string;
  severity: 'WARNING' | 'CRITICAL';
  enabled: boolean;
  threshold_value: number;
  evaluation_window_minutes: number;
  min_sample_count: number;
  consecutive_failures_required: number;
  cooldown_minutes: number;
  updated_at_ist?: string;
}

export interface PlatformIncidentItem {
  id: number;
  title: string;
  severity: 'WARNING' | 'CRITICAL';
  status: 'Open' | 'Investigating' | 'Mitigated' | 'Resolved';
  source_alert_id?: number | null;
  source_alert_key?: string | null;
  assigned_to_id?: number | null;
  assigned_to_name?: string | null;
  created_by_name?: string | null;
  root_cause?: string | null;
  resolution_summary?: string | null;
  started_at_ist: string;
  acknowledged_at_ist?: string | null;
  resolved_at_ist?: string | null;
  duration_seconds: number;
}

export interface PlatformIncidentDetail extends PlatformIncidentItem {
  notes: { id: number; author_name: string; note: string; created_at_ist: string }[];
  related_errors: {
    fingerprint: string;
    error_type: string;
    endpoint: string;
    summary: string;
    occurrence_count: number;
    last_seen_ist: string;
  }[];
}

export interface PlatformNotificationItem {
  id: number;
  alert_id?: number | null;
  notification_type?: string;
  channel: string;
  recipient: string;
  title: string;
  message: string;
  delivery_status: string;
  failure_reason?: string | null;
  retry_count?: number;
  max_retries?: number;
  next_retry_at_ist?: string | null;
  created_at_ist: string;
  sent_at_ist?: string | null;
}

export interface PlatformNotificationSettingsResponse {
  settings: {
    email_enabled: boolean;
    notify_on_recovery: boolean;
    external_monitor_enabled: boolean;
    external_monitor_provider: string;
    last_external_check_at_ist?: string | null;
  };
  smtp_status: {
    connected: boolean;
    sender_email: string;
    owner_recipients: string[];
  };
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
  has_next: boolean;
  has_prev: boolean;
}

export interface PlatformSaasOverviewData {
  total_companies: number;
  active_companies: number;
  suspended_companies: number;
  total_registered_users: number;
  daily_active_users_24h: number;
  weekly_active_users_7d: number;
  monthly_active_users_30d: number;
  new_company_registrations_30d: { date: string; count: number }[];
  platform_usage_trends: { feature: string; hits: number }[];
  subscription_metrics?: null;
  subscription_note: string;
}

export interface PlatformCompanyDirectoryItem {
  id: number;
  code: string;
  name: string;
  status: string;
  manager_count?: number;
  artisan_count?: number;
  city?: string | null;
  state?: string | null;
  owner_name?: string | null;
  owner_email?: string | null;
  suspension_reason?: string | null;
  rejection_reason?: string | null;
  reviewed_at?: string | null;
  registered_users: number;
  last_activity_at?: string | null;
  created_at: string;
}

export interface PlatformPermissionCatalogItem {
  key: string;
  name: string;
  description: string;
}

export interface PlatformSessionItem {
  session_id: string;
  ip_address?: string | null;
  device_label?: string | null;
  is_active: boolean;
  revoke_reason?: string | null;
  created_at: string;
  last_activity_at: string;
  expires_at: string;
}

export interface PlatformUsageData {
  daily_active_users: number;
  weekly_active_users: number;
  monthly_active_users: number;
  active_companies: number;
  most_used_features: { endpoint: string; request_count: number; avg_ms: number }[];
  peak_usage_periods: { period: string; requests: number }[];
}

export interface PlatformCompanyMetadataItem {
  id: number;
  code: string;
  name: string;
  status: string;
  is_deleted: boolean;
  registered_users: number;
  created_at: string;
}

export interface PlatformAuditLogItem {
  id: number;
  audit_ref: string;
  actor: string;
  actor_role: string;
  action: string;
  target: string;
  result: string;
  ip_address?: string | null;
  timestamp_ist: string;
}

export interface UserSessionItem {
  session_id: string;
  ip_address?: string | null;
  device_label?: string | null;
  user_agent?: string | null;
  is_active: boolean;
  is_current: boolean;
  created_at: string;
  last_activity_at: string;
  expires_at: string;
}

export interface SecurityAlertItem {
  id: number;
  action: string;
  ip_address?: string | null;
  user_agent?: string | null;
  details?: string | null;
  timestamp_ist: string;
  created_at: string;
}

export interface UserInvitationItem {
  id: number;
  business_id: number;
  invited_by_id?: number | null;
  email?: string | null;
  phone?: string | null;
  full_name: string;
  role: string;
  access_start_time: string;
  access_end_time: string;
  status: string;
  expires_at: string;
  accepted_at?: string | null;
  created_at: string;
  dev_invite_token?: string | null;
}

// --- STEP 6: ANALYTICS & REPORTING INTERFACES ---
export interface TrendDataPoint {
  date: string;
  pieces_given: number;
  pieces_received: number;
  wages_earned: number;
  payouts_made: number;
}

export interface RecentActivityItem {
  id: string;
  category: string;
  title: string;
  description: string;
  amount?: number | null;
  pieces?: number | null;
  date: string;
  timestamp_ist: string;
}

export interface DashboardMetricsResponse {
  total_registered_women: number;
  active_women: number;
  total_pieces_given: number;
  total_pieces_received: number;
  total_pending_pieces: number;
  total_accepted_work_value: number;
  total_wages_earned: number;
  total_advances: number;
  total_payments: number;
  total_outstanding_payable: number;
  trends: TrendDataPoint[];
  recent_activity: RecentActivityItem[];
}

export interface ReportColumn {
  key: string;
  label: string;
  align?: 'left' | 'center' | 'right';
  format?: 'currency' | 'number' | 'date' | 'badge' | 'text';
}

export interface ReportResponse {
  report_type: string;
  report_title: string;
  date_preset?: string | null;
  start_date?: string | null;
  end_date?: string | null;
  total_records: number;
  summary_metrics: Record<string, any>;
  columns: ReportColumn[];
  rows: Record<string, any>[];
}

export interface ReportFilterParams {
  report_type: string;
  date_preset?: string;
  start_date?: string;
  end_date?: string;
  worker_id?: number;
  item_id?: number;
  search_query?: string;
}

// --- ARTISAN PENDING WORK & NON-SUBMISSION REPORT INTERFACES ---
export interface PendingWorkDistributionItem {
  distribution_id: number;
  batch_code: string;
  worker_id: number;
  artisan_name: string;
  serial_number: string;
  town: string;
  phone: string;
  issue_date: string;
  item_name: string;
  knot_style?: string | null;
  rate_per_piece: number;
  given_pcs: number;
  received_pcs: number;
  rejected_pcs: number;
  remaining_pcs: number;
  days_pending: number;
  is_zero_return: boolean;
}

export interface ArtisanPendingGroup {
  worker_id: number;
  artisan_name: string;
  serial_number: string;
  town: string;
  phone: string;
  total_given: number;
  total_received: number;
  total_rejected: number;
  total_pending: number;
  is_zero_submission: boolean;
  distributions: PendingWorkDistributionItem[];
}

export interface PendingWorkSummary {
  total_artisans_with_pending: number;
  total_pieces_given: number;
  total_pieces_received: number;
  total_pieces_pending: number;
  artisans_zero_submissions: number;
}

export interface PendingWorkReportResponse {
  start_date: string;
  end_date: string;
  date_preset?: string | null;
  summary: PendingWorkSummary;
  distributions: PendingWorkDistributionItem[];
  artisan_groups: ArtisanPendingGroup[];
  available_towns: string[];
  available_designs: string[];
}

export interface PendingWorkFilterParams {
  start_date?: string;
  end_date?: string;
  date_preset?: string;
  q?: string;
  town?: string;
  item_name?: string;
}

export const api = new ApiClient();
