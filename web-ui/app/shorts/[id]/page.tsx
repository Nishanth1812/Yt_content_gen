'use client';

import { useState, useEffect } from 'react';
import { useRouter, useParams } from 'next/navigation';
import { api, Short } from '@/lib/api';

export default function ShortReview() {
  const router = useRouter();
  const params = useParams();
  const shortId = params.id as string;
  const [short, setShort] = useState<Short | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    loadShort();
  }, [shortId]);

  const loadShort = async () => {
    try {
      const data = await api.fetchShort(shortId);
      setShort(data);
    } catch (error) {
      console.error('Failed to load short:', error);
    } finally {
      setLoading(false);
    }
  };

  const handleApprove = async () => {
    if (!short) return;
    try {
      await api.approveShort(short.id);
      router.push('/');
    } catch (error) {
      alert('Failed to approve short');
    }
  };

  const handleReject = async () => {
    if (!short) return;
    try {
      await api.rejectShort(short.id);
      router.push('/');
    } catch (error) {
      alert('Failed to reject short');
    }
  };

  if (loading) return <div className="min-h-screen flex items-center justify-center"><div className="w-8 h-8 border-4 border-indigo-500 border-t-transparent rounded-full animate-spin"></div></div>;
  if (!short) return <div className="min-h-screen flex items-center justify-center text-slate-500">Short not found</div>;

  return (
    <div className="min-h-screen pb-20 bg-[#050505]">
      <header className="studio-header sticky top-0 z-10">
        <div className="max-w-[1600px] mx-auto px-6 h-20 flex items-center">
          <button onClick={() => router.push('/')} className="text-sm font-medium text-slate-400 hover:text-white flex items-center gap-2 transition-colors">
            ← Back to Library
          </button>
        </div>
      </header>

      <main className="max-w-[1600px] mx-auto px-6 py-10">
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-12">
          {/* Video Column */}
          <div className="lg:col-span-1">
            <div className="sticky top-28">
              <div className="bg-black rounded-xl overflow-hidden shadow-2xl shadow-black/50 aspect-[9/16] relative group border border-white/10">
                <video
                  src={`/api/video/${short.id}`}
                  controls
                  className="w-full h-full object-cover"
                  poster="/placeholder-poster.jpg"
                >
                  Your browser does not support the video tag.
                </video>
              </div>
              
              <div className="mt-6 studio-panel rounded-xl p-6">
                <h3 className="text-xs font-bold text-slate-500 uppercase tracking-wider mb-4">Production Data</h3>
                <div className="space-y-4 text-sm">
                  <div className="flex justify-between border-b border-white/5 pb-2">
                    <span className="text-slate-400">Duration</span>
                    <span className="font-mono text-slate-200">{short.duration.toFixed(1)}s</span>
                  </div>
                  <div className="flex justify-between border-b border-white/5 pb-2">
                    <span className="text-slate-400">Archetype</span>
                    <span className="font-medium text-indigo-400">{short.archetype}</span>
                  </div>
                  {short.content_category && (
                    <div className="flex justify-between border-b border-white/5 pb-2">
                      <span className="text-slate-400">Category</span>
                      <span className="font-medium text-slate-200">{short.content_category.replace(/_/g, ' ')}</span>
                    </div>
                  )}
                  {short.mood && (
                    <div className="flex justify-between border-b border-white/5 pb-2">
                      <span className="text-slate-400">Mood</span>
                      <span className="font-medium text-slate-200">{short.mood.replace(/_/g, ' ')}</span>
                    </div>
                  )}
                  <div className="flex justify-between">
                    <span className="text-slate-400">Created</span>
                    <span className="text-slate-200">{new Date(short.created_at).toLocaleDateString()}</span>
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* Content Column */}
          <div className="lg:col-span-2 space-y-8">
            <div className="studio-panel rounded-2xl p-8">
              <div className="mb-8">
                <h1 className="text-4xl font-bold text-white mb-4 tracking-tight leading-tight">{short.titles[0]}</h1>
                <div className="flex flex-wrap gap-2">
                  {short.tags?.map((tag, i) => (
                    <span key={i} className="px-3 py-1 bg-white/5 border border-white/10 rounded-full text-xs font-medium text-slate-400">
                      #{tag}
                    </span>
                  ))}
                </div>
              </div>

              <div className="grid grid-cols-1 gap-8">
                <div>
                  <h3 className="text-xs font-bold text-slate-500 uppercase tracking-wider mb-3">Description</h3>
                  <textarea 
                    readOnly
                    className="w-full h-32 bg-[#0A0A0A] border border-white/10 rounded-xl p-4 text-slate-300 text-sm leading-relaxed resize-none focus:outline-none focus:border-indigo-500/50 transition-colors font-mono"
                    value={short.description || "No description generated."}
                  />
                </div>
              </div>

              <div className="mt-8 pt-8 border-t border-white/5">
                <h3 className="text-xs font-bold text-slate-500 uppercase tracking-wider mb-4">Voice Script</h3>
                <div className="bg-[#0A0A0A] rounded-xl p-6 border border-white/10 text-lg leading-relaxed text-slate-300 font-serif italic">
                  "{short.script}"
                </div>
              </div>
            </div>

            {short.status === 'pending_approval' && (
              <div className="studio-panel rounded-2xl p-6 sticky bottom-6 border-t border-white/10 shadow-2xl shadow-black/50">
                <div className="flex gap-4">
                  <button
                    onClick={handleReject}
                    className="flex-1 px-6 py-4 rounded-xl border border-rose-500/20 text-rose-400 font-bold hover:bg-rose-500/10 hover:border-rose-500/40 transition-all uppercase tracking-wider text-sm"
                  >
                    Reject Production
                  </button>
                  <button
                    onClick={handleApprove}
                    className="flex-[2] px-6 py-4 rounded-xl bg-white text-black font-bold shadow-[0_0_20px_rgba(255,255,255,0.1)] hover:bg-slate-200 hover:shadow-[0_0_30px_rgba(255,255,255,0.2)] hover:-translate-y-0.5 transition-all uppercase tracking-wider text-sm"
                  >
                    Approve & Schedule
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      </main>
    </div>
  );
}
