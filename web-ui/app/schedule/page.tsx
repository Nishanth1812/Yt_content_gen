'use client';

import { useState, useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { api, Schedule } from '@/lib/api';

export default function SchedulePage() {
  const router = useRouter();
  const [schedule, setSchedule] = useState<Schedule | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    loadSchedule();
    const interval = setInterval(loadSchedule, 30000);
    return () => clearInterval(interval);
  }, []);

  const loadSchedule = async () => {
    try {
      const data = await api.fetchSchedule();
      setSchedule(data);
    } catch (error) {
      console.error('Failed to load schedule:', error);
    } finally {
      setLoading(false);
    }
  };

  const handleTogglePause = async () => {
    try {
      if (schedule?.upload_paused) {
        await api.resumeUploads();
      } else {
        await api.pauseUploads();
      }
      await loadSchedule();
    } catch (error) {
      alert('Failed to toggle uploads');
    }
  };

  return (
    <div className="min-h-screen">
      <header className="glass-header sticky top-0 z-10">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 h-16 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="w-8 h-8 bg-gradient-to-br from-indigo-500 to-violet-500 rounded-lg shadow-lg shadow-indigo-500/20 flex items-center justify-center">
              <span className="text-white font-bold text-lg">P</span>
            </div>
            <h1 className="text-xl font-bold text-gradient">
              PlotFlicks Studio
            </h1>
          </div>
          <nav className="flex gap-1 bg-white/5 p-1 rounded-lg border border-white/5">
            <a href="/" className="px-4 py-1.5 text-sm font-medium text-slate-400 hover:text-white rounded-md transition-colors">
              Dashboard
            </a>
            <a href="/schedule" className="px-4 py-1.5 text-sm font-medium text-white bg-white/10 shadow-sm rounded-md transition-all">
              Schedule
            </a>
          </nav>
        </div>
      </header>

      <main className="max-w-4xl mx-auto px-4 py-8">
        <div className="glass-panel rounded-2xl p-6 mb-8 flex items-center justify-between">
          <div>
            <h2 className="text-lg font-bold text-white">Upload System Status</h2>
            <div className="flex items-center gap-2 mt-1">
              <span className={`w-2 h-2 rounded-full ${schedule?.upload_paused ? 'bg-amber-500' : 'bg-emerald-500 animate-pulse'}`}></span>
              <p className="text-sm text-slate-400">
                {schedule?.upload_paused ? 'Uploads are currently paused' : 'System is active and processing uploads'}
              </p>
            </div>
          </div>
          <button
            onClick={handleTogglePause}
            className={`px-6 py-2.5 rounded-xl font-medium transition-all border ${
              schedule?.upload_paused
                ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20 hover:bg-emerald-500/20 shadow-lg shadow-emerald-500/10'
                : 'bg-amber-500/10 text-amber-400 border-amber-500/20 hover:bg-amber-500/20'
            }`}
          >
            {schedule?.upload_paused ? '▶ Resume Uploads' : '⏸ Pause Uploads'}
          </button>
        </div>

        <div className="glass-panel rounded-2xl overflow-hidden">
          <div className="px-6 py-4 border-b border-white/5 bg-white/5">
            <h2 className="font-bold text-white">Upcoming Queue</h2>
          </div>

          {loading ? (
            <div className="p-12 text-center text-slate-500">Loading schedule...</div>
          ) : schedule && schedule.scheduled_shorts.length === 0 ? (
            <div className="p-12 text-center">
              <div className="w-12 h-12 bg-white/5 rounded-full flex items-center justify-center mx-auto mb-3 text-xl">📅</div>
              <p className="text-slate-300 font-medium">Queue is empty</p>
              <p className="text-slate-500 text-sm mt-1">Approve shorts to add them to the schedule</p>
            </div>
          ) : (
            <div className="divide-y divide-white/5">
              {schedule?.scheduled_shorts.map((short) => (
                <div key={short.id} className="p-6 hover:bg-white/5 transition-colors group">
                  <div className="flex items-start gap-4">
                    <div className="w-16 h-16 bg-white/10 rounded-lg flex-shrink-0 overflow-hidden border border-white/5">
                      {/* Thumbnail placeholder */}
                      <div className="w-full h-full bg-white/5 animate-pulse"></div>
                    </div>
                    
                    <div className="flex-1 min-w-0">
                      <h3 className="font-bold text-slate-200 truncate group-hover:text-indigo-400 transition-colors">
                        {short.titles[0]}
                      </h3>
                      <div className="flex items-center gap-3 mt-1 text-sm text-slate-500">
                        <span className="px-2 py-0.5 bg-white/5 rounded text-xs font-medium text-slate-400 border border-white/5">
                          {short.archetype}
                        </span>
                        <span>{short.duration.toFixed(1)}s</span>
                      </div>
                    </div>

                    <div className="text-right">
                      {short.scheduled_upload_time && (
                        <div className="flex flex-col items-end">
                          <span className="text-sm font-bold text-slate-200">
                            {new Date(short.scheduled_upload_time).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                          </span>
                          <span className="text-xs text-slate-500 font-medium">
                            {new Date(short.scheduled_upload_time).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' })}
                          </span>
                        </div>
                      )}
                      <span className={`inline-block mt-2 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider rounded-full border ${
                        short.status === 'uploaded' 
                          ? 'bg-slate-500/10 text-slate-400 border-slate-500/20' 
                          : 'bg-blue-500/10 text-blue-400 border-blue-500/20'
                      }`}>
                        {short.status}
                      </span>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </main>
    </div>
  );
}
