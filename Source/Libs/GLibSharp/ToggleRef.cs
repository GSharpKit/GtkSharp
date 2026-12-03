// GLib.ToggleRef.cs - GLib ToggleRef class implementation
//
// Author: Mike Kestner <mkestner@novell.com>
//
// Copyright <c> 2007, 2011 Novell, Inc.
//
// This program is free software; you can redistribute it and/or
// modify it under the terms of version 2 of the Lesser GNU General 
// Public License as published by the Free Software Foundation.
//
// This program is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
// Lesser General Public License for more details.
//
// You should have received a copy of the GNU Lesser General Public
// License along with this program; if not, write to the
// Free Software Foundation, Inc., 59 Temple Place - Suite 330,
// Boston, MA 02111-1307, USA.


using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Linq;

namespace GLib {

	internal class ToggleRef : IDisposable {

		bool hardened;
		IntPtr handle;
		object reference;
		GCHandle gch;

		// The wrapper's managed type. A queued unref (PerformQueuedUnrefs) runs after the wrapper was finalized, so a
		// crash in its native call would name no object; with this one field a crash dump can say which kind it was.
		readonly Type wrapperType;

		// The queued unref in progress, for crash dumps: written before the native call in PerformQueuedUnrefs.
		// A native object freed by an extra unref elsewhere crashes there, long after the code that caused it.
		static (Type Type, IntPtr Handle) CurrentQueuedUnref;

		// The wrapper type and native address whose queued unref is running, or (null, 0).
		internal static (Type Type, IntPtr Handle) QueuedUnrefInProgress => CurrentQueuedUnref;

		// Serializes Free () so the queued unref (PerformQueuedUnrefs) and an
		// explicit Dispose () racing on the same instance can't both issue a
		// native remove_toggle_ref/unref. Per-instance: different ToggleRefs
		// never contend, so draining the queue stays parallel-friendly.
		readonly object free_lock = new object ();

		// What the object trace recorded for each wrapper (TraceConstruction runs from the Raw setter and from the
		// constructor, so usually two entries). A free or a finalization is matched to its own wrapper this way,
		// never to an older wrapper of the same native address. Filled only while recording, so a wrapper costs
		// nothing extra when the trace is off; cleared when a recording starts.
		static readonly Dictionary<ToggleRef, List<string>> RecordedTraces = new Dictionary<ToggleRef, List<string>> ();

		internal void AddRecordedTrace (string trace)
		{
			lock (RecordedTraces) {
				if (!RecordedTraces.TryGetValue (this, out List<string> traces)) {
					RecordedTraces [this] = traces = new List<string> (2);
					Object.ObjectTraceRecordingCreated++;
				}
				traces.Add (trace);
			}
		}

		// The latest trace of this wrapper in the current recording, or null when it was not recorded.
		internal string RecordedTrace {
			get {
				lock (RecordedTraces)
					return RecordedTraces.TryGetValue (this, out List<string> traces) ? traces [traces.Count - 1] : null;
			}
		}

		// With Object.TraceObjectConstruction: this wrapper's own construction trace. Filled only while that tracing is
		// on, so it costs nothing otherwise; used by QueuedFreeTraces instead of an entry looked up by address.
		static readonly Dictionary<ToggleRef, string> ConstructionTraces = new Dictionary<ToggleRef, string> ();

		internal void SetConstructionTrace (string trace)
		{
			lock (ConstructionTraces)
				ConstructionTraces [this] = trace;
		}

		string TakeConstructionTrace ()
		{
			lock (ConstructionTraces) {
				if (!ConstructionTraces.TryGetValue (this, out string trace))
					return null;
				ConstructionTraces.Remove (this);
				return trace;
			}
		}

		public override string ToString ()
		{
			return $"{wrapperType} {handle.ToInt64 ()}";
		}

		internal static void ClearRecordedTraces ()
		{
			lock (RecordedTraces)
				RecordedTraces.Clear ();
		}

		public ToggleRef (GLib.Object target)
		{
			handle = target.Handle;
			wrapperType = target.GetType ();
			gch = GCHandle.Alloc (this);
			reference = target;
			g_object_add_toggle_ref (target.Handle, ToggleNotifyCallback, (IntPtr) gch);
			g_object_unref (target.Handle);
		}

		public IntPtr Handle {
			get { return handle; }
		}

		public GLib.Object Target {
			get {
				if (reference == null)
					return null;
				else if (reference is GLib.Object)
					return reference as GLib.Object;

				WeakReference weak = (WeakReference)reference;
				return weak.Target as GLib.Object;
			}
		}

		public void Dispose ()
		{
			lock (PendingDestroys) {
				PendingDestroys.Remove (this);
			}
			Free ();
		}

  		void Free ()
  		{
			IntPtr h;

			// Capture-and-null the handle atomically: a second, concurrent Free ()
			// on this instance sees IntPtr.Zero and bails out, instead of issuing a
			// second remove_toggle_ref/unref on the same GObject (the double free
			// that surfaces as an AccessViolationException).
			//
			// NOTE: this only dedups double-frees of THIS ToggleRef. It does NOT
			// hide a genuine ownership bug such as double-wrapping one GObject in
			// two wrappers (two ToggleRefs) or a transfer-none pointer wrapped as
			// owned — those still fault. Keep G_DEBUG=fatal-warnings on in debug
			// so GLib's ref_count criticals still surface those.
			lock (free_lock) {
				if (handle == IntPtr.Zero)
					return;
				h = handle;
				handle = IntPtr.Zero;
			}

			// Dropping the last reference runs the GObject dispose/finalize chain
			// synchronously, which can re-enter gtk-sharp (disposing children, etc.).
			// Do it OUTSIDE the lock so that re-entrancy on this thread, or another
			// thread's Free (), can never deadlock against a native callback.
			if (hardened)
				g_object_unref (h);
			else
				g_object_remove_toggle_ref (h, ToggleNotifyCallback, (IntPtr) gch);

			reference = null;

			QueueGCHandleFree ();

			if (Object.IsRecordingObjectTrace) {
				// Only this wrapper's own entries: scanning every recorded entry for the handle made each free O(n)
				// and added the entries of earlier wrappers of a reused address again and again.
				List<string> traces;
				lock (RecordedTraces) {
					if (RecordedTraces.TryGetValue (this, out traces))
						RecordedTraces.Remove (this);
				}

				if (traces != null) {
					foreach (string trace in traces)
						Object.ObjectTraceRecordingRemoved.Add ((h, trace));
					Object.ObjectTraceRecordingTransient++;
				} else {
					Object.ObjectTraceRecordingOldRemoved++;
				}
			}

			if (Object.TraceObjectConstruction) {
				Object.ObjectConstructionTraces.RemoveAll (x => x.Item1 == h);
				TakeConstructionTrace ();
			}
		}

		internal void Harden ()
		{
			// Added for the benefit of GnomeProgram.  It releases a final ref in
			// an atexit handler which causes toggle ref notifications to occur after 
			// our delegates are gone, so we need a mechanism to override the 
			// notifications.  This method effectively leaks all objects which invoke it, 
			// but since it is only used by Gnome.Program, which is a singleton object 
			// with program duration persistence, who cares.

			g_object_ref (handle);
			g_object_remove_toggle_ref (handle, ToggleNotifyCallback, (IntPtr) gch);
			if (reference is WeakReference)
				reference = (reference as WeakReference).Target;
			hardened = true;
		}

		void Toggle (bool is_last_ref)
		{
			if (is_last_ref && reference is GLib.Object)
				reference = new WeakReference (reference);
			else if (!is_last_ref && reference is WeakReference) {
				WeakReference weak = reference as WeakReference;
				if (weak.IsAlive)
					reference = weak.Target;
			}
		}

		[UnmanagedFunctionPointer (CallingConvention.Cdecl)]
		delegate void ToggleNotifyHandler (IntPtr data, IntPtr handle, bool is_last_ref);

		static void RefToggled (IntPtr data, IntPtr handle, bool is_last_ref)
		{
			try {
				GCHandle gch = (GCHandle) data;
				ToggleRef tref = (ToggleRef)gch.Target;
				tref?.Toggle (is_last_ref);
			} catch (Exception e) {
				ExceptionManager.RaiseUnhandledException (e, false);
			}
		}

		static ToggleNotifyHandler toggle_notify_callback;
		static ToggleNotifyHandler ToggleNotifyCallback {
			get {
				if (toggle_notify_callback == null)
					toggle_notify_callback = new ToggleNotifyHandler (RefToggled);
				return toggle_notify_callback;
			}
		}

		static List<GCHandle> PendingGCHandleFrees = new List<GCHandle> ();
		static bool gc_idle_queued;

		public void QueueGCHandleFree ()
		{
			lock (PendingGCHandleFrees) {
				PendingGCHandleFrees.Add (gch);
				if (!gc_idle_queued){
					Timeout.Add (50, new TimeoutHandler (PerformGCHandleFrees));
					gc_idle_queued = true;
				}
			}
		}

		static bool PerformGCHandleFrees ()
		{
			GCHandle[] handles;

			lock (PendingGCHandleFrees){
				handles = new GCHandle [PendingGCHandleFrees.Count];
				PendingGCHandleFrees.CopyTo (handles, 0);
				PendingGCHandleFrees.Clear ();
				gc_idle_queued = false;
			}

			foreach (GCHandle r in handles)
				r.Free ();

			return false;
		}

		static List<ToggleRef> PendingDestroys = new List<ToggleRef> ();
		static bool idle_queued;

		public void QueueUnref ()
		{
			lock (PendingDestroys) {
				PendingDestroys.Add (this);
				if (!idle_queued){
					Timeout.Add (50, new TimeoutHandler (PerformQueuedUnrefs));
					idle_queued = true;
				}
			}
		}

		static bool PerformQueuedUnrefs ()
		{
			ToggleRef[] references;

			lock (PendingDestroys){
				references = new ToggleRef [PendingDestroys.Count];
				PendingDestroys.CopyTo (references, 0);
				PendingDestroys.Clear ();
				idle_queued = false;
			}

			foreach (ToggleRef r in references)
			{
				CurrentQueuedUnref = (r.wrapperType, r.handle);

				// Its own construction trace: the first entry for the address may belong to an older wrapper
				if (Object.TraceObjectConstruction && r.TakeConstructionTrace () is string trace)
					Object.QueuedFreeTraces.Add (trace);

				// Queued unrefs come from Dispose (false), i.e. the wrapper was finalized instead of disposed.
				// Its own trace: the latest entry for the handle may belong to another wrapper of the same native
				// object (disposed properly), and a wrapper made while recording was off has none.
				if (Object.IsRecordingObjectTrace && r.RecordedTrace is string recorded)
					Object.ObjectTraceRecordingFinalized.Add ((r.handle, recorded));

				r.Free ();
			}

			CurrentQueuedUnref = default;
			return false;
		}
		[UnmanagedFunctionPointer(CallingConvention.Cdecl)]
		delegate void d_g_object_add_toggle_ref(IntPtr raw, ToggleNotifyHandler notify_cb, IntPtr data);
		static d_g_object_add_toggle_ref g_object_add_toggle_ref = FuncLoader.LoadFunction<d_g_object_add_toggle_ref>(FuncLoader.GetProcAddress(GLibrary.Load(Library.GObject), "g_object_add_toggle_ref"));
		[UnmanagedFunctionPointer(CallingConvention.Cdecl)]
		delegate void d_g_object_remove_toggle_ref(IntPtr raw, ToggleNotifyHandler notify_cb, IntPtr data);
		static d_g_object_remove_toggle_ref g_object_remove_toggle_ref = FuncLoader.LoadFunction<d_g_object_remove_toggle_ref>(FuncLoader.GetProcAddress(GLibrary.Load(Library.GObject), "g_object_remove_toggle_ref"));
		[UnmanagedFunctionPointer(CallingConvention.Cdecl)]
		delegate IntPtr d_g_object_ref(IntPtr raw);
		static d_g_object_ref g_object_ref = FuncLoader.LoadFunction<d_g_object_ref>(FuncLoader.GetProcAddress(GLibrary.Load(Library.GObject), "g_object_ref"));
		[UnmanagedFunctionPointer(CallingConvention.Cdecl)]
		delegate void d_g_object_unref(IntPtr raw);
		static d_g_object_unref g_object_unref = FuncLoader.LoadFunction<d_g_object_unref>(FuncLoader.GetProcAddress(GLibrary.Load(Library.GObject), "g_object_unref"));

	}
}

