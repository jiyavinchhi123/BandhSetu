import React, { useState, useEffect } from 'react';
import {
  Package,
  Plus,
  Search,
  Edit2,
  CheckCircle,
  XCircle,
  AlertCircle,
  Tag,
  RefreshCw,
} from 'lucide-react';
import { api, ItemCatalogue } from '../services/api';
import { useAuth } from '../context/AuthContext';
import { useToast } from '../context/ToastContext';
import { useLanguage } from '../context/LanguageContext';
import { formatINR, formatIndianDate } from '../utils/formatters';
import { translateEntityName } from '../utils/translations';

export const Items: React.FC = () => {
  const { role } = useAuth();
  const { showToast } = useToast();
  const { t, language } = useLanguage();
  const isAdmin = role === 'admin';

  const [items, setItems] = useState<ItemCatalogue[]>([]);
  const [loading, setLoading] = useState(true);
  const [searchQuery, setSearchQuery] = useState('');
  const [filterActive, setFilterActive] = useState<boolean | null>(null);

  // Modals state
  const [isAddModalOpen, setIsAddModalOpen] = useState(false);
  const [editingItem, setEditingItem] = useState<ItemCatalogue | null>(null);

  // Form State
  const [formData, setFormData] = useState({
    item_name: '',
    item_type: '',
    is_sarkam: false,
    is_choot: false,
    price_per_piece: '',
    description: '',
    is_active: true,
  });
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    fetchItems();
  }, [searchQuery, filterActive]);

  const fetchItems = async () => {
    try {
      setLoading(true);
      const params: { q?: string; active_only?: boolean } = {};
      if (searchQuery.trim()) params.q = searchQuery.trim();
      if (filterActive !== null) params.active_only = filterActive;

      const data = await api.getItems(params);
      const sorted = [...data].sort((a, b) => a.id - b.id);
      setItems(sorted);
    } catch (err: any) {
      showToast({
        type: 'error',
        title: 'Error Fetching Items',
        message: err.message || 'Failed to fetch items catalogue',
      });
    } finally {
      setLoading(false);
    }
  };

  const handleOpenAdd = () => {
    setFormData({
      item_name: '',
      item_type: '',
      is_sarkam: false,
      is_choot: false,
      price_per_piece: '',
      description: '',
      is_active: true,
    });
    setIsAddModalOpen(true);
  };

  const handleOpenEdit = (item: ItemCatalogue) => {
    setEditingItem(item);
    setFormData({
      item_name: item.item_name,
      item_type: item.item_type || '',
      is_sarkam: !!item.is_sarkam,
      is_choot: !!item.is_choot,
      price_per_piece: item.price_per_piece.toString(),
      description: item.description || '',
      is_active: item.is_active,
    });
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!formData.item_name.trim()) {
      showToast({
        type: 'error',
        title: 'Missing Required Field',
        message: 'Item Name is required',
      });
      return;
    }
    const price = parseFloat(formData.price_per_piece);
    if (isNaN(price) || price <= 0) {
      showToast({
        type: 'error',
        title: 'Invalid Price',
        message: 'Please enter a valid price per piece greater than 0',
      });
      return;
    }

    try {
      setSubmitting(true);
      if (editingItem) {
        await api.updateItem(editingItem.id, {
          item_name: formData.item_name.trim(),
          item_type: formData.item_type.trim() || undefined,
          is_sarkam: formData.is_sarkam,
          is_choot: formData.is_choot,
          price_per_piece: price,
          description: formData.description.trim() || undefined,
          is_active: formData.is_active,
        });
        showToast({
          type: 'success',
          title: 'Item Updated',
          message: 'Item specifications updated successfully',
        });
        setEditingItem(null);
      } else {
        await api.createItem({
          item_name: formData.item_name.trim(),
          item_type: formData.item_type.trim() || undefined,
          is_sarkam: formData.is_sarkam,
          is_choot: formData.is_choot,
          price_per_piece: price,
          description: formData.description.trim() || undefined,
          is_active: formData.is_active,
        });
        showToast({
          type: 'success',
          title: 'Item Added',
          message: 'New item added to catalogue',
        });
        setIsAddModalOpen(false);
      }
      fetchItems();
    } catch (err: any) {
      showToast({
        type: 'error',
        title: 'Operation Failed',
        message: err.message || 'Failed to save item',
      });
    } finally {
      setSubmitting(false);
    }
  };

  const handleToggleStatus = async (item: ItemCatalogue) => {
    try {
      const updated = await api.toggleItemStatus(item.id);
      showToast({
        type: 'success',
        title: 'Status Updated',
        message: `Item "${item.item_name}" is now ${updated.is_active ? 'Active' : 'Inactive'}`,
      });
      setItems((prev) => prev.map((i) => (i.id === item.id ? updated : i)));
    } catch (err: any) {
      showToast({
        type: 'error',
        title: 'Toggle Failed',
        message: err.message || 'Failed to toggle item status',
      });
    }
  };

  const totalItems = items.length;
  const activeItemsCount = items.filter((i) => i.is_active).length;

  return (
    <div className="space-y-6 pb-20 md:pb-6">
      {/* Header with Title and Add Button */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="font-serif text-2xl sm:text-3xl font-bold text-[#30232A] tracking-tight">
              {t('bandhej_item_catalogue', 'Bandhej Item & Price Catalogue')}
            </h1>
            <span className="px-3 py-0.5 text-xs font-semibold rounded-full bg-[#FCEDEC] text-[#A20D38] border border-[#F0E1E1]">
              {totalItems} {t('designs_unit', 'Designs')}
            </span>
          </div>
          <p className="text-xs text-[#786773] mt-1">Manage Bandhani design items, knotting styles, and price protection rates</p>
        </div>

        {isAdmin && (
          <button
            onClick={handleOpenAdd}
            className="inline-flex items-center justify-center gap-2 px-5 py-2.5 bg-[#A20D38] hover:bg-[#880D32] text-white font-medium text-sm rounded-full shadow-xs transition-all active:scale-95"
          >
            <Plus className="w-4 h-4" />
            <span>{t('add_new_item', 'Add New Item')}</span>
          </button>
        )}
      </div>

      {/* Metrics Row */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <div className="bg-white p-5 rounded-3xl border border-[#F0E1E1] shadow-2xs flex items-center gap-3">
          <div className="w-11 h-11 rounded-2xl bg-[#FCEDEC] text-[#A20D38] flex items-center justify-center shrink-0">
            <Package className="w-5 h-5" />
          </div>
          <div>
            <div className="font-serif text-2xl font-bold text-[#30232A]">{totalItems}</div>
            <div className="text-xs text-[#786773] font-medium">{t('total_designs', 'Total Designs')}</div>
          </div>
        </div>

        <div className="bg-white p-5 rounded-3xl border border-[#F0E1E1] shadow-2xs flex items-center gap-3">
          <div className="w-11 h-11 rounded-2xl bg-emerald-50 text-emerald-700 flex items-center justify-center shrink-0">
            <CheckCircle className="w-5 h-5" />
          </div>
          <div>
            <div className="font-serif text-2xl font-bold text-emerald-800">{activeItemsCount}</div>
            <div className="text-xs text-[#786773] font-medium">{t('active_designs', 'Active Designs')}</div>
          </div>
        </div>
      </div>

      {/* Search & Filter Toolbar */}
      <div className="bg-white p-4 rounded-3xl border border-[#F0E1E1] shadow-2xs flex flex-col md:flex-row gap-3 items-center justify-between">
        <div className="relative w-full md:w-96">
          <Search className="w-4 h-4 text-[#786773] absolute left-3.5 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder={t('search_items_placeholder', "Search items by design name or serial no... (e.g. 'Soni', '1', '2')")}
            className="w-full pl-10 pr-12 py-2.5 bg-[#FFF9F6] border border-[#F0E1E1] rounded-full text-xs sm:text-sm text-[#30232A] focus:outline-none focus:ring-2 focus:ring-[#A20D38]/20 focus:border-[#A20D38] transition-all"
          />
          {searchQuery && (
            <button
              onClick={() => setSearchQuery('')}
              className="absolute right-3.5 top-1/2 -translate-y-1/2 text-xs text-[#786773] hover:text-[#A20D38] font-semibold"
            >
              Clear
            </button>
          )}
        </div>

        <div className="flex items-center gap-2 overflow-x-auto pb-1 sm:pb-0 flex-nowrap w-full md:w-auto">
          <button
            onClick={() => setFilterActive(null)}
            className={`px-3.5 py-1.5 rounded-full text-xs font-semibold whitespace-nowrap transition-all ${filterActive === null
              ? 'bg-[#A20D38] text-white shadow-2xs'
              : 'bg-white text-[#786773] hover:bg-[#FCEDEC] hover:text-[#A20D38] border border-[#F0E1E1]'
              }`}
          >
            {t('all', 'All')} ({totalItems})
          </button>
          <button
            onClick={() => setFilterActive(true)}
            className={`px-3.5 py-1.5 rounded-full text-xs font-semibold whitespace-nowrap transition-all ${filterActive === true
              ? 'bg-emerald-700 text-white shadow-2xs'
              : 'bg-white text-emerald-800 hover:bg-emerald-50 border border-emerald-200'
              }`}
          >
            {t('active_only', 'Active Only')}
          </button>
          <button
            onClick={() => setFilterActive(false)}
            className={`px-3.5 py-1.5 rounded-full text-xs font-semibold whitespace-nowrap transition-all ${filterActive === false
              ? 'bg-rose-700 text-white shadow-2xs'
              : 'bg-white text-rose-800 hover:bg-rose-50 border border-rose-200'
              }`}
          >
            {t('inactive', 'Inactive')}
          </button>
          <button
            onClick={fetchItems}
            title="Refresh"
            className="p-2 text-[#786773] hover:text-[#A20D38] bg-white hover:bg-[#FCEDEC] border border-[#F0E1E1] rounded-full transition-all shrink-0 ml-auto md:ml-0 shadow-2xs"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {/* Items List - Desktop Table & Mobile Cards */}
      {loading ? (
        <div className="bg-white rounded-2xl border border-slate-200 p-12 text-center">
          <div className="inline-block animate-spin rounded-full h-8 w-8 border-4 border-brand-500 border-t-transparent mb-3" />
          <p className="text-sm text-slate-500">Loading item catalogue...</p>
        </div>
      ) : items.length === 0 ? (
        <div className="bg-white rounded-2xl border border-slate-200 p-12 text-center">
          <Package className="w-12 h-12 text-slate-300 mx-auto mb-3" />
          <h3 className="text-base font-semibold text-slate-800">No items found</h3>
          <p className="text-xs text-slate-500 mt-1 max-w-sm mx-auto">
            {searchQuery
              ? `No designs matching "${searchQuery}". Try a different keyword.`
              : 'The catalogue is currently empty. Add your first Bandhej design item.'}
          </p>
          {isAdmin && !searchQuery && (
            <button
              onClick={handleOpenAdd}
              className="mt-4 px-4 py-2 bg-brand-600 text-white text-xs font-medium rounded-xl hover:bg-brand-700 transition-colors"
            >
              Add First Item
            </button>
          )}
        </div>
      ) : (
        <>
          {/* Desktop Table View */}
          <div className="hidden md:block bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="bg-slate-50 border-b border-slate-200 text-xs font-semibold text-slate-600 uppercase tracking-wider">
                  <th className="py-3.5 px-4">{t('col_serial_no', 'Serial No.')}</th>
                  <th className="py-3.5 px-4">{t('col_design_name', 'Design / Item Name')}</th>
                  <th className="py-3.5 px-4">{t('col_type', 'Type')}</th>
                  <th className="py-3.5 px-4">{t('col_work_option', 'Work Option')}</th>
                  <th className="py-3.5 px-4 text-right">{t('col_price_piece', 'Price / Piece')}</th>
                  <th className="py-3.5 px-4 text-center">{t('col_status', 'Status')}</th>
                  <th className="py-3.5 px-4 text-center">{t('col_created', 'Created')}</th>
                  {isAdmin && <th className="py-3.5 px-4 text-right">{t('col_actions', 'Actions')}</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 text-sm">
                {items.map((item) => (
                  <tr
                    key={item.id}
                    className="hover:bg-slate-50/80 transition-colors group"
                  >
                    <td className="py-3.5 px-4">
                      <span className="font-mono text-xs font-bold text-slate-700 bg-slate-100 px-2.5 py-1 rounded-md border border-slate-200">
                        {item.id}
                      </span>
                    </td>
                    <td className="py-3.5 px-4">
                      <div className="font-semibold text-slate-900">{translateEntityName(item.item_name, language)}</div>
                    </td>
                    <td className="py-3.5 px-4">
                      {item.item_type ? (
                        <span className="bg-slate-100 text-slate-800 font-medium px-2 py-0.5 rounded text-xs border border-slate-200">
                          {translateEntityName(item.item_type, language)}
                        </span>
                      ) : (
                        <span className="text-slate-400 text-xs">—</span>
                      )}
                    </td>
                    <td className="py-3.5 px-4">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        {item.is_sarkam && (
                          <span className="bg-indigo-50 text-indigo-700 font-semibold px-2 py-0.5 rounded text-[11px] border border-indigo-200">
                            {language === 'gu' ? 'સરકમ' : 'Sarkam'}
                          </span>
                        )}
                        {item.is_choot && (
                          <span className="bg-amber-50 text-amber-800 font-semibold px-2 py-0.5 rounded text-[11px] border border-amber-200">
                            {language === 'gu' ? 'છૂટ' : 'Choot'}
                          </span>
                        )}
                        {!item.is_sarkam && !item.is_choot && (
                          <span className="text-slate-400 text-xs">—</span>
                        )}
                      </div>
                    </td>
                    <td className="py-3.5 px-4 text-right">
                      <span className="font-bold text-slate-900 text-base">
                        {formatINR(item.price_per_piece, true)}
                      </span>
                    </td>
                    <td className="py-3.5 px-4 text-center">
                      <span
                        className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs font-medium ${item.is_active
                          ? 'bg-emerald-100 text-emerald-800 border border-emerald-200'
                          : 'bg-slate-100 text-slate-600 border border-slate-200'
                          }`}
                      >
                        {item.is_active ? (language === 'gu' ? 'સક્રિય' : 'Active') : (language === 'gu' ? 'નિષ્ક્રિય' : 'Inactive')}
                      </span>
                    </td>
                    <td className="py-3.5 px-4 text-center text-xs text-slate-500">
                      {formatIndianDate(item.created_at)}
                    </td>
                    {isAdmin && (
                      <td className="py-3.5 px-4 text-right space-x-2">
                        <button
                          onClick={() => handleOpenEdit(item)}
                          className="p-1.5 text-slate-500 hover:text-brand-600 hover:bg-brand-50 rounded-lg transition-colors"
                          title="Edit Item"
                        >
                          <Edit2 className="w-4 h-4" />
                        </button>
                        <button
                          onClick={() => handleToggleStatus(item)}
                          className={`p-1.5 rounded-lg transition-colors ${item.is_active
                            ? 'text-slate-400 hover:text-rose-600 hover:bg-rose-50'
                            : 'text-slate-400 hover:text-emerald-600 hover:bg-emerald-50'
                            }`}
                          title={item.is_active ? 'Deactivate Item' : 'Activate Item'}
                        >
                          {item.is_active ? (
                            <XCircle className="w-4 h-4" />
                          ) : (
                            <CheckCircle className="w-4 h-4" />
                          )}
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* Mobile Cards View */}
          <div className="grid grid-cols-1 gap-3.5 md:hidden">
            {items.map((item) => (
              <div
                key={item.id}
                className="bg-white p-5 rounded-3xl border border-[#F0E1E1] shadow-2xs space-y-3 relative overflow-hidden"
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="space-y-1.5 flex-1 min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="font-mono text-xs font-semibold text-[#880D32] bg-[#FCEDEC] px-2.5 py-0.5 rounded-full border border-[#F0E1E1]">
                        #{item.id}
                      </span>
                      <h3 className="font-serif font-bold text-[#30232A] text-base leading-snug">
                        {translateEntityName(item.item_name, language)}
                      </h3>
                      <span
                        className={`px-2.5 py-0.5 rounded-full text-[10px] font-semibold border ${item.is_active
                          ? 'bg-emerald-50 text-emerald-800 border-emerald-200'
                          : 'bg-stone-100 text-[#786773] border-stone-200'
                          }`}
                      >
                        {item.is_active ? (language === 'gu' ? 'સક્રિય' : 'Active') : (language === 'gu' ? 'નિષ્ક્રિય' : 'Inactive')}
                      </span>
                    </div>

                    <div className="flex items-center gap-1.5 flex-wrap pt-0.5">
                      {item.item_type && (
                        <span className="text-xs font-medium text-[#786773] bg-[#FFF9F6] px-2.5 py-0.5 rounded-full border border-[#F0E1E1]">
                          {translateEntityName(item.item_type, language)}
                        </span>
                      )}
                      {item.is_sarkam && (
                        <span className="bg-[#FCEDEC] text-[#A20D38] font-semibold px-2 py-0.5 rounded-full text-[10px] border border-[#F0E1E1]">
                          {language === 'gu' ? 'સરકમ' : 'Sarkam'}
                        </span>
                      )}
                      {item.is_choot && (
                        <span className="bg-amber-50 text-amber-900 font-semibold px-2 py-0.5 rounded-full text-[10px] border border-amber-200">
                          {language === 'gu' ? 'છૂટ' : 'Choot'}
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="text-right shrink-0">
                    <div className="font-serif text-lg font-bold text-[#A20D38]">
                      {formatINR(item.price_per_piece, true)}
                    </div>
                    <div className="text-[10px] text-[#786773] font-medium">{language === 'gu' ? 'ભાવ / પીસ' : 'per piece'}</div>
                  </div>
                </div>

                <div className="flex items-center justify-between text-xs text-[#786773] pt-3 border-t border-[#F0E1E1] gap-2 flex-wrap">
                  <span className="text-[11px]">Added: {formatIndianDate(item.created_at)}</span>

                  {isAdmin && (
                    <div className="flex items-center gap-2 ml-auto">
                      <button
                        onClick={() => handleOpenEdit(item)}
                        className="px-3 py-1.5 text-xs font-semibold text-[#30232A] bg-white hover:bg-[#FCEDEC] hover:text-[#A20D38] rounded-full border border-[#F0E1E1] flex items-center gap-1 transition-all active:scale-95 shadow-2xs"
                      >
                        <Edit2 className="w-3 h-3 text-[#A20D38]" /> Edit
                      </button>
                      <button
                        onClick={() => handleToggleStatus(item)}
                        className={`px-3 py-1.5 text-xs font-semibold rounded-full flex items-center gap-1 transition-all active:scale-95 shadow-2xs ${item.is_active
                          ? 'text-rose-700 bg-rose-50 hover:bg-rose-100 border border-rose-200'
                          : 'text-emerald-700 bg-emerald-50 hover:bg-emerald-100 border border-emerald-200'
                          }`}
                      >
                        {item.is_active ? 'Deactivate' : 'Activate'}
                      </button>
                    </div>
                  )}
                </div>
              </div>
            ))}
          </div>
        </>
      )}

      {/* Add / Edit Item Modal */}
      {(isAddModalOpen || editingItem) && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-4 bg-slate-950/60 backdrop-blur-sm animate-fade-in">
          <div className="bg-white rounded-3xl max-w-lg w-full p-5 sm:p-6 shadow-2xl border border-slate-200 max-h-[92vh] overflow-y-auto">
            <div className="flex items-center justify-between pb-4 border-b border-slate-100">
              <div className="flex items-center gap-2.5">
                <div className="p-2 rounded-xl bg-brand-50 text-brand-600">
                  <Tag className="w-5 h-5" />
                </div>
                <div>
                  <h3 className="font-bold text-slate-900 text-lg">
                    {editingItem
                      ? t('edit_bandhej_item', 'Edit Bandhej Item')
                      : t('add_new_item_design', 'Add New Item Design')}
                  </h3>
                  <p className="text-xs text-slate-500">
                    {editingItem
                      ? `${t('updating_design_prefix', 'Updating design #')}${editingItem.id}`
                      : t('register_new_design_desc', 'Register a new design and knot tie piece rate')}
                  </p>
                </div>
              </div>
              <button
                onClick={() => {
                  setIsAddModalOpen(false);
                  setEditingItem(null);
                }}
                className="text-slate-400 hover:text-slate-600 p-1 rounded-lg"
              >
                ✕
              </button>
            </div>

            <form onSubmit={handleSubmit} className="mt-4 space-y-4">
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">
                  {t('item_design_name_label', 'Item / Design Name')} <span className="text-rose-500">*</span>
                </label>
                <input
                  type="text"
                  required
                  value={formData.item_name}
                  onChange={(e) =>
                    setFormData({ ...formData, item_name: e.target.value })
                  }
                  placeholder={t('item_design_name_placeholder', 'e.g. Royal Khatri Saree, Rani Bandhani Dupatta')}
                  className="w-full px-3.5 py-2.5 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    {t('item_type_label', 'Type (Suit, Dupatta, Saree...)')}
                  </label>
                  <input
                    type="text"
                    value={formData.item_type}
                    onChange={(e) =>
                      setFormData({ ...formData, item_type: e.target.value })
                    }
                    placeholder={t('item_type_placeholder', 'e.g. Saree, Suit, Dupatta')}
                    className="w-full px-3.5 py-2.5 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500"
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    {t('price_per_piece_label', 'Price per Piece (₹)')} <span className="text-rose-500">*</span>
                  </label>
                  <div className="relative">
                    <span className="absolute left-3.5 top-1/2 -translate-y-1/2 text-slate-400 text-sm font-semibold">
                      ₹
                    </span>
                    <input
                      type="number"
                      step="0.01"
                      min="1"
                      required
                      value={formData.price_per_piece}
                      onChange={(e) =>
                        setFormData({ ...formData, price_per_piece: e.target.value })
                      }
                      placeholder="180.00"
                      className="w-full pl-8 pr-3.5 py-2.5 bg-slate-50 border border-slate-200 rounded-xl text-sm font-semibold focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500"
                    />
                  </div>
                </div>
              </div>

              {/* Work Option: Sarkam or Choot checkboxes */}
              <div className="p-3 bg-slate-50 rounded-xl border border-slate-200 space-y-1.5">
                <label className="block text-xs font-semibold text-slate-700">
                  {t('work_option_sarkam_choot', 'Work Option (Sarkam / Choot)')}
                </label>
                <div className="flex items-center gap-6 pt-1">
                  <label className="flex items-center gap-2 text-xs font-medium text-slate-800 cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={formData.is_sarkam}
                      onChange={(e) =>
                        setFormData({ ...formData, is_sarkam: e.target.checked })
                      }
                      className="w-4 h-4 rounded text-brand-600 focus:ring-brand-500 border-slate-300"
                    />
                    <span>{t('sarkam_label', 'Sarkam')}</span>
                  </label>
                  <label className="flex items-center gap-2 text-xs font-medium text-slate-800 cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={formData.is_choot}
                      onChange={(e) =>
                        setFormData({ ...formData, is_choot: e.target.checked })
                      }
                      className="w-4 h-4 rounded text-brand-600 focus:ring-brand-500 border-slate-300"
                    />
                    <span>{t('choot_label', 'Choot')}</span>
                  </label>
                </div>
              </div>

              <div className="flex items-center gap-2">
                <input
                  type="checkbox"
                  id="is_active_toggle"
                  checked={formData.is_active}
                  onChange={(e) =>
                    setFormData({ ...formData, is_active: e.target.checked })
                  }
                  className="w-4 h-4 rounded text-brand-600 focus:ring-brand-500"
                />
                <label
                  htmlFor="is_active_toggle"
                  className="text-xs font-medium text-slate-700 cursor-pointer select-none"
                >
                  {t('active_in_catalogue_label', 'Active in Work Distribution Catalogue')}
                </label>
              </div>

              {editingItem && (
                <div className="p-3 bg-amber-50 rounded-xl border border-amber-200/80 flex items-start gap-2.5 text-amber-900 text-xs">
                  <AlertCircle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
                  <span>
                    <strong>{t('price_change_policy_title', 'Price Change Policy:')}</strong>{' '}
                    {t('price_change_policy_desc', 'Updating the price here applies exclusively to new work consignments. Past worker ledger batches will maintain their historical rate.')}
                  </span>
                </div>
              )}

              <div className="flex items-center justify-end gap-3 pt-3 border-t border-slate-100">
                <button
                  type="button"
                  onClick={() => {
                    setIsAddModalOpen(false);
                    setEditingItem(null);
                  }}
                  className="px-4 py-2.5 text-xs font-medium text-slate-600 hover:bg-slate-100 rounded-xl transition-colors"
                >
                  {t('cancel', 'Cancel')}
                </button>
                <button
                  type="submit"
                  disabled={submitting}
                  className="px-5 py-2.5 text-xs font-medium text-white bg-brand-600 hover:bg-brand-700 rounded-xl shadow-sm transition-all disabled:opacity-50"
                >
                  {submitting
                    ? t('saving_btn', 'Saving...')
                    : editingItem
                      ? t('update_catalogue_btn', 'Update Catalogue')
                      : t('add_to_catalogue_btn', 'Add to Catalogue')}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
