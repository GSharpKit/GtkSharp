// This is free and unencumbered software released into the public domain.
// Happy coding!!! - GtkSharp Team

using System;
using Gtk;
using WebKit2;

namespace Samples
{
	[Section(ContentType = typeof(WebView), Category = Category.Widgets)]
	class WebKit2WebviewSection : ListSection
	{
		// Name of the message handlers available to JavaScript as
		// window.webkit.messageHandlers.<name>.postMessage(...)
		const string MessageHandler = "gtksharp";
		const string ReplyHandler = "gtksharpReply";

		const string Page = @"<!DOCTYPE html>
<html>
<head>
<title>WebKit2GtkSharp JavaScript test</title>
<style>
  body { font-family: sans-serif; margin: 12px; }
  #counter { font-size: 2em; font-weight: bold; }
  #log { color: #555; font-family: monospace; }
</style>
</head>
<body>
  <h3>WebKit2GtkSharp &amp; JavaScript</h3>
  <p>Counter: <span id='counter'>0</span></p>
  <p>
    <button onclick='sendToCSharp()'>Send message to C#</button>
    <button onclick='askCSharp()'>Ask C# (with reply)</button>
  </p>
  <p id='log'></p>
  <script>
    var counter = 0;

    // Called from C# with EvaluateJavascript
    function setCounter(value) {
      counter = value;
      document.getElementById('counter').textContent = counter;
      return 'counter is now ' + counter;
    }

    function log(text) {
      document.getElementById('log').textContent = text;
    }

    // JS -> C#: fire and forget
    function sendToCSharp() {
      window.webkit.messageHandlers." + MessageHandler + @".postMessage({ counter: counter, time: new Date().toISOString() });
      log('message sent');
    }

    // JS -> C# -> JS: postMessage returns a promise resolved by C#
    async function askCSharp() {
      try {
        var answer = await window.webkit.messageHandlers." + ReplyHandler + @".postMessage(counter);
        log('C# replied: ' + answer);
      } catch (e) {
        log('C# rejected: ' + e);
      }
    }
  </script>
</body>
</html>";

		WebView webView;
		int counter;

		public WebKit2WebviewSection()
		{
			AddItem(ShowJavaScript());
		}

		protected override void Dispose(bool disposing)
		{
			// Multiple Dispose calls should be OK.
			if (Disposed) return;

			if (disposing)
			{
				webView?.Dispose ();
			}

			Disposed = true;

			base.Dispose(disposing);
		}

		protected bool Disposed { get; private set; }

		public (string, Widget) ShowJavaScript()
		{
			var box = new Box (Orientation.Vertical, 5);

			if (!WebKit2.Global.IsSupported) {
				box.PackStart (new Label ("webkit2gtk-4.1 is not installed"), false, false, 0);
				return ($"{nameof(WebView)} (WebKit2):", box);
			}

			ApplicationOutput.WriteLine ($"WebKit {WebKit2.Global.MajorVersion}.{WebKit2.Global.MinorVersion}.{WebKit2.Global.MicroVersion}");

			// Message handlers must be registered before the page is loaded
			var userContentManager = new UserContentManager ();
			userContentManager.RegisterScriptMessageHandler (MessageHandler);
			userContentManager.RegisterScriptMessageHandlerWithReply (ReplyHandler);

			// JS -> C#
			userContentManager.ScriptMessageReceived += (s, e) => {
				var value = e.Value.JsValue;
				ApplicationOutput.WriteLine (s, $"ScriptMessageReceived:\t{value.ToJson (0)}");
			};

			// JS -> C# -> JS: answer the promise returned by postMessage()
			userContentManager.ScriptMessageWithReplyReceived += (s, e) => {
				ApplicationOutput.WriteLine (s, $"ScriptMessageWithReplyReceived:\t{e.Value}");

				if (e.Value.IsNumber && e.Value.ToInt32 () < 0)
					e.Reply.ReturnErrorMessage ("negative numbers are not allowed");
				else
					e.Reply.ReturnValue (JavaScriptCore.Value.NewString (e.Value.Context, $"{e.Value} squared is {Math.Pow (e.Value.ToDouble (), 2)}"));

				e.RetVal = true;
			};

			// A user script is injected into every page before it loads
			userContentManager.AddScript (new UserScript (
				"window.gtksharp = { injected: new Date().toISOString() };",
				UserContentInjectedFrames.AllFrames,
				UserScriptInjectionTime.Start,
				null, null));

			webView = new WebView (userContentManager) {
				HeightRequest = 300,
				WidthRequest = 600,
				Hexpand = true
			};
			webView.Settings.EnableDeveloperExtras = true; // right click -> Inspect Element
			webView.Settings.EnableWriteConsoleMessagesToStdout = true;

			webView.LoadChanged += (s, e) => {
				ApplicationOutput.WriteLine (s, $"LoadChanged:\t{e.LoadEvent}");
			};

			webView.LoadFailed += (s, e) => {
				ApplicationOutput.WriteLine (s, $"LoadFailed:\t{e.FailingUri}");
			};

			// C# -> JS: call a function defined in the page
			var buttons = new Box (Orientation.Horizontal, 5);

			var increment = new Button ("C# → JS: counter + 1");
			increment.Clicked += (s, e) => RunJavaScript ($"setCounter({++counter})");
			buttons.PackStart (increment, false, false, 0);

			var reset = new Button ("C# → JS: reset");
			reset.Clicked += (s, e) => { counter = 0; RunJavaScript ("setCounter(0)"); };
			buttons.PackStart (reset, false, false, 0);

			var inspector = new Button ("Inspector");
			inspector.Clicked += (s, e) => webView.Inspector.Show ();
			buttons.PackStart (inspector, false, false, 0);

			var reload = new Button ("Reload page");
			reload.Clicked += (s, e) => webView.LoadHtml (Page, "about:blank");
			buttons.PackStart (reload, false, false, 0);

			box.PackStart (buttons, false, false, 0);

			// Free text JavaScript console
			var console = new Box (Orientation.Horizontal, 5);
			var entry = new Entry {
				Text = "document.title + ' / ' + navigator.userAgent",
				PlaceholderText = "JavaScript expression",
				Hexpand = true
			};
			var run = new Button ("Run JavaScript");
			run.Clicked += (s, e) => RunJavaScript (entry.Text);
			entry.Activated += (s, e) => RunJavaScript (entry.Text);
			console.PackStart (entry, true, true, 0);
			console.PackStart (run, false, false, 0);
			box.PackStart (console, false, false, 0);

			var examples = new Box (Orientation.Horizontal, 5);
			foreach (var script in new[] {
				"1 + 2 * 3",
				"[1, 2, 3].map(x => x * x)",
				"({ name: 'GtkSharp', injected: window.gtksharp.injected })",
				"document.body.style.background = 'lightyellow'",
				"throw new Error('Boom')"
			}) {
				var example = new Button (script.Length > 28 ? script.Substring (0, 28) + "…" : script) { TooltipText = script };
				example.Clicked += (s, e) => { entry.Text = script; RunJavaScript (script); };
				examples.PackStart (example, false, false, 0);
			}
			box.PackStart (examples, false, false, 0);

			box.PackStart (webView, true, true, 0);

			webView.LoadHtml (Page, "about:blank");

			return ($"{nameof(WebView)} (WebKit2) with JavaScript:", box);
		}

		void RunJavaScript (string script)
		{
			ApplicationOutput.WriteLine ($"EvaluateJavascript:\t{script}");

			webView.EvaluateJavascript (script, null, null, null, (source, result) => {
				try {
					var value = webView.EvaluateJavascriptFinish (result);
					ApplicationOutput.WriteLine ($"  → {Describe (value)}");
				} catch (GLib.GException e) {
					// JavaScript exceptions are reported as a GError
					ApplicationOutput.WriteLine ($"  → exception: {e.Message}");
				}
			});
		}

		static string Describe (JavaScriptCore.Value value)
		{
			if (value == null || value.IsUndefined)
				return "undefined";
			if (value.IsNull)
				return "null";
			if (value.IsString)
				return $"\"{value}\" (string)";
			if (value.IsNumber)
				return $"{value.ToDouble ()} (number)";
			if (value.IsBoolean)
				return $"{value} (boolean)";
			if (value.IsArray || value.IsObject)
				return $"{value.ToJson (0)} ({(value.IsArray ? "array" : "object")})";

			return value.ToString ();
		}
	}
}
