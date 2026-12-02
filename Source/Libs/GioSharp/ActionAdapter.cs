// ActionAdapter.cs - customizations to GLib.ActionAdapter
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

namespace GLib {
	using System;
	using System.Runtime.InteropServices;

	public partial class ActionAdapter {
		// The generated binding passed action_name and target_value in, not out (GioSharp.metadata hides it).
		[UnmanagedFunctionPointer (CallingConvention.Cdecl)]
		delegate bool d_g_action_parse_detailed_name(IntPtr detailed_name, out IntPtr action_name, out IntPtr target_value, out IntPtr error);
		static d_g_action_parse_detailed_name g_action_parse_detailed_name = FuncLoader.LoadFunction<d_g_action_parse_detailed_name>(FuncLoader.GetProcAddress(GLibrary.Load(Library.Gio), "g_action_parse_detailed_name"));

		[UnmanagedFunctionPointer (CallingConvention.Cdecl)]
		delegate void d_g_variant_unref(IntPtr value);
		static d_g_variant_unref g_variant_unref = FuncLoader.LoadFunction<d_g_variant_unref>(FuncLoader.GetProcAddress(GLibrary.Load(Library.GLib), "g_variant_unref"));

		/// <summary>
		/// Splits a detailed action name, "app.save" or "win.zoom(2)", into the action name and its target
		/// (null when it has none). Throws a GException when the name or the target cannot be parsed.
		/// </summary>
		public static bool ParseDetailedName (string detailed_name, out string action_name, out GLib.Variant target_value)
		{
			IntPtr native_detailed_name = GLib.Marshaller.StringToPtrGStrdup (detailed_name);
			try {
				bool ret = g_action_parse_detailed_name (native_detailed_name, out IntPtr native_action_name, out IntPtr native_target_value, out IntPtr error);
				if (error != IntPtr.Zero)
					throw new GLib.GException (error);

				// Both are transfer full: the string is freed here, and the Variant wrapper takes over the reference.
				action_name = GLib.Marshaller.PtrToStringGFree (native_action_name);
				if (native_target_value == IntPtr.Zero) {
					target_value = null;
				} else {
					// Variant (IntPtr) adds its own reference (ref_sink of a non-floating value), so drop ours.
					target_value = new GLib.Variant (native_target_value);
					g_variant_unref (native_target_value);
				}

				return ret;
			} finally {
				GLib.Marshaller.Free (native_detailed_name);
			}
		}
	}
}
