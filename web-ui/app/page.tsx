'use client';

import { useState, useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { api, Short } from '@/lib/api';

const STATUS_STYLES = {
  pending_approval: 'bg-amber-500/10 text-amber-400 border-amber-500/20',
  approved: 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20',
  scheduled: 'bg-blue-500/10 text-blue-400 border-blue-500/20',
  uploaded: 'bg-slate-500/10 text-slate-400 border-slate-500/20',
  failed: 'bg-rose-500/10 text-rose-400 border-rose-500/20',
  rejected: 'bg-rose-500/5 text-rose-500/50 border-rose-500/10',
};

export default function Dashboard() {
  const router = useRouter();
  const [shorts, setShorts] = useState<Short[]>([]);
  const [filter, setFilter] = useState<string>('all');
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    loadShorts();
  }, [filter]);

  const loadShorts = async () => {
    try {
      const data = await api.fetchShorts(filter === 'all' ? undefined : filter);
      setShorts(data);
    } catch (error) {
      console.error('Failed to load shorts:', error);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#050505]">
      <header className="studio-header sticky top-0 z-10">
        <div className="max-w-[1600px] mx-auto px-6 h-20 flex items-center justify-between">
          <div className="flex items-center gap-4">
            <div className="w-10 h-10 bg-white rounded-full flex items-center justify-center shadow-[0_0_15px_rgba(255,255,255,0.2)]">
              <span className="text-black font-bold text-xl">P</span>
            </div>
            <h1 className="text-2xl font-bold tracking-tight text-white">
              PLOTFLICKS <span className="text-slate-500 font-light">STUDIO</span>
            </h1>
          </div>
          <nav className="flex gap-2">
            <a href="/" className="px-5 py-2 text-sm font-medium text-black bg-white rounded-full transition-all">
              Library
            </a>
            <a href="/schedule" className="px-5 py-2 text-sm font-medium text-slate-400 hover:text-white transition-colors">
              Schedule
            </a>
          </nav>
        </div>
      </header>

      <main className="max-w-[1600px] mx-auto px-6 py-10">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-6 mb-12">
          <div>
            <h2 className="text-3xl font-light text-white tracking-wide">Productions</h2>
            <p className="text-slate-500 mt-2 font-light">Manage your generated mystery shorts</p>
          </div>
          
          <div className="flex gap-2 p-1 bg-[#111] rounded-full border border-white/5">
            {['all', 'pending_approval', 'approved', 'scheduled', 'uploaded'].map((status) => (
              <button
                key={status}
                onClick={() => setFilter(status)}
                className={`px-6 py-2 text-sm font-medium rounded-full transition-all ${
                  filter === status
                    ? 'bg-white text-black shadow-lg'
                    : 'text-slate-500 hover:text-white'
                }`}
              >
                {status.replace('_', ' ').replace(/\b\w/g, l => l.toUpperCase())}
              </button>
            ))}
          </div>
        </div>

        {loading ? (
          <div className="grid grid-cols-1 md:grid-cols-3 xl:grid-cols-4 gap-8 animate-pulse">
            {[1, 2, 3, 4].map(i => (
              <div key={i} className="aspect-[9/16] bg-[#111] rounded-xl"></div>
            ))}
          </div>
        ) : shorts.length === 0 ? (
          <div className="text-center py-32 border border-dashed border-white/5 rounded-3xl">
            <h3 className="text-xl font-light text-white">No productions found</h3>
            <p className="text-slate-500 mt-2">Generate content to populate your library</p>
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-3 xl:grid-cols-4 gap-8">
            {shorts.map((short) => (
              <div
                key={short.id}
                onClick={() => router.push(`/shorts/${short.id}`)}
                className="group cursor-pointer"
              >
                <div className="aspect-[9/16] bg-[#111] rounded-xl overflow-hidden relative border border-white/5 transition-all duration-500 group-hover:border-white/20 group-hover:shadow-[0_0_30px_rgba(255,255,255,0.05)]">
                  {/* Placeholder for video thumbnail - in real app would be an img */}
                  <div className="absolute inset-0 bg-gradient-to-b from-transparent to-black/90"></div>
                  
                  <div className="absolute top-4 left-4">
                    <span className={`px-3 py-1 text-[10px] font-bold tracking-wider uppercase rounded-sm ${
                      short.status === 'pending_approval' ? 'bg-amber-500 text-black' :
                      short.status === 'approved' ? 'bg-emerald-500 text-black' :
                      short.status === 'uploaded' ? 'bg-white text-black' :
                      'bg-slate-800 text-white'
                    }`}>
                      {short.status.replace('_', ' ')}
                    </span>
                  </div>

                  <div className="absolute bottom-0 left-0 right-0 p-6 transform translate-y-2 group-hover:translate-y-0 transition-transform duration-500">
                    <p className="text-xs font-bold text-slate-400 uppercase tracking-widest mb-2">
                      {short.content_category?.replace(/_/g, ' ') || short.archetype}
                    </p>
                    <h3 className="text-xl font-bold text-white leading-tight mb-3 group-hover:text-slate-200">
                      {short.titles[0]}
                    </h3>
                    <div className="flex items-center justify-between text-xs text-slate-500 border-t border-white/10 pt-3 opacity-0 group-hover:opacity-100 transition-opacity duration-500">
                      <span>{short.duration.toFixed(1)}s</span>
                      <span>{new Date(short.created_at).toLocaleDateString()}</span>
                    </div>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </main>
    </div>
  );
}
