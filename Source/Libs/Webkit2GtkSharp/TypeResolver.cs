using System;
using System.Runtime.CompilerServices;

namespace WebKit2
{
	// GLib.GType.LookupType() derives managed type names from the native type name
	// ("GtkWidget" -> "Gtk.Widget"). That heuristic cannot map "WebKitJavascriptResult"
	// to WebKit2.JavascriptResult or "JSCValue" to JavaScriptCore.Value, and the generated
	// ObjectManager only registers GObject classes. Without this resolver boxed/opaque
	// values (for instance the argument of UserContentManager.ScriptMessageReceived)
	// cannot be converted from a GLib.Value.
	static class TypeResolver
	{
		[ModuleInitializer]
		internal static void Initialize ()
		{
			GLib.GType.ResolveType += Resolve;
		}

		static Type Resolve (GLib.GType gtype, string gtype_name)
		{
			if (string.IsNullOrEmpty (gtype_name))
				return null;

			string name = null;
			if (gtype_name.StartsWith ("WebKit", StringComparison.Ordinal))
				name = "WebKit2." + gtype_name.Substring (6);
			else if (gtype_name == "JSCException")
				name = "JavaScriptCore.JSException";
			else if (gtype_name.StartsWith ("JSC", StringComparison.Ordinal))
				name = "JavaScriptCore." + gtype_name.Substring (3);

			return name == null ? null : typeof (TypeResolver).Assembly.GetType (name);
		}
	}
}

#if !NET5_0_OR_GREATER
namespace System.Runtime.CompilerServices
{
	[AttributeUsage (AttributeTargets.Method, Inherited = false)]
	sealed class ModuleInitializerAttribute : Attribute
	{
	}
}
#endif
