#!/usr/bin/env python3
"""
gir2gapi.py - Convert GObject-Introspection (.gir) files into the GAPI
"raw api" XML format consumed by GapiFixup / GapiCodegen.

The classic gapi2xml.pl parser works on C headers and sources. Libraries
such as WebKitGTK declare their types through macros and implement them in
C++, so the header parser misses most classes, properties and signals.
The GIR files contain the complete API, so we translate those instead.

Usage:
  gir2gapi.py -o Out-api.xml \
      --gir /usr/share/gir-1.0/WebKit2-4.1.gir:WebKit2:Library.Webkit2 \
      --gir /usr/share/gir-1.0/JavaScriptCore-4.1.gir:JavaScriptCore:Library.JavaScriptCore

Each --gir argument is  <gir-file>:<C# namespace>:<library expression>.
Included GIR files are looked up in the directories given with --girdir
(default /usr/share/gir-1.0) and are only used to resolve type names.
"""

import argparse
import os
import re
import sys
import xml.etree.ElementTree as ET

CORE = "http://www.gtk.org/introspection/core/1.0"
C = "http://www.gtk.org/introspection/c/1.0"
GLIB = "http://www.gtk.org/introspection/glib/1.0"


def q(ns, tag):
    return "{%s}%s" % (ns, tag)


T = lambda tag: q(CORE, tag)
CA = lambda a: q(C, a)
GA = lambda a: q(GLIB, a)

FUNDAMENTALS = {
    "none": "void",
    "utf8": "gchar*",
    "filename": "gchar*",
    "gboolean": "gboolean",
    "gchar": "gchar",
    "guchar": "guchar",
    "gint": "gint",
    "guint": "guint",
    "gshort": "gshort",
    "gushort": "gushort",
    "glong": "glong",
    "gulong": "gulong",
    "gint8": "gint8",
    "guint8": "guint8",
    "gint16": "gint16",
    "guint16": "guint16",
    "gint32": "gint32",
    "guint32": "guint32",
    "gint64": "gint64",
    "guint64": "guint64",
    "gfloat": "gfloat",
    "gdouble": "gdouble",
    "gsize": "gsize",
    "gssize": "gssize",
    "goffset": "goffset",
    "gintptr": "gintptr",
    "guintptr": "guintptr",
    "gpointer": "gpointer",
    "gconstpointer": "gconstpointer",
    "gunichar": "gunichar",
    "GType": "GType",
    "va_list": "va_list",
}

CONTAINERS = {
    "GLib.List": "GList*",
    "GLib.SList": "GSList*",
    "GLib.HashTable": "GHashTable*",
    "GLib.Array": "GArray*",
    "GLib.PtrArray": "GPtrArray*",
    "GLib.ByteArray": "GByteArray*",
}

CSHARP_KEYWORDS = set()


def pascal(name):
    parts = re.split(r"[_\-]+", name)
    return "".join(p[:1].upper() + p[1:] for p in parts if p)


def norm_ctype(ct):
    """Translate a C type into the gapi notation: 'const gchar*' -> 'const-gchar*'."""
    ct = ct.strip()
    ct = re.sub(r"\bvolatile\s+", "", ct)
    # 'const gchar* const*' -> 'const gchar**'
    ct = re.sub(r"\*\s*const\s*\*", "**", ct)
    ct = re.sub(r"\s*const\s*$", "", ct)
    const = False
    if ct.startswith("const "):
        const = True
        ct = ct[6:]
    ct = re.sub(r"\s+\*", "*", ct)
    ct = re.sub(r"\s+", " ", ct).strip()
    if const:
        ct = "const-" + ct
    return ct


class TypeTable:
    """Maps GIR type names ('Ns.Name') to (c_type, kind)."""

    def __init__(self, girdirs):
        self.girdirs = girdirs
        self.types = {}
        self.parents = {}
        self.implements = {}
        self.loaded = set()

    def find_gir(self, name, version):
        fname = "%s-%s.gir" % (name, version)
        for d in self.girdirs:
            p = os.path.join(d, fname)
            if os.path.exists(p):
                return p
        return None

    def load(self, path):
        path = os.path.abspath(path)
        if path in self.loaded:
            return None
        self.loaded.add(path)
        root = ET.parse(path).getroot()
        for inc in root.findall(T("include")):
            p = self.find_gir(inc.get("name"), inc.get("version"))
            if p:
                self.load(p)
            else:
                sys.stderr.write("warning: include %s-%s not found\n" % (inc.get("name"), inc.get("version")))
        nsel = root.find(T("namespace"))
        ns = nsel.get("name")
        for el in nsel:
            tag = el.tag.split("}")[1]
            name = el.get("name")
            if not name:
                continue
            ctype = el.get(CA("type")) or el.get(GA("type-name"))
            if tag == "class":
                full = "%s.%s" % (ns, name)
                parent = el.get("parent")
                if parent:
                    self.parents[full] = parent if "." in parent else ns + "." + parent
                self.implements[full] = {i.get("name") if "." in i.get("name") else ns + "." + i.get("name")
                                         for i in el.findall(T("implements"))}
            if tag in ("class", "interface", "record", "union"):
                if ctype:
                    self.types["%s.%s" % (ns, name)] = (ctype, tag)
            elif tag in ("enumeration", "bitfield", "callback"):
                if ctype:
                    self.types["%s.%s" % (ns, name)] = (ctype, tag)
            elif tag == "alias":
                t = el.find(T("type"))
                if t is not None:
                    self.types["%s.%s" % (ns, name)] = (ctype, "alias:" + (t.get(CA("type")) or t.get("name")))
        return root

    def inherited_interfaces(self, full):
        """Interfaces implemented by the ancestors of the class 'full'."""
        result = set()
        p = self.parents.get(full)
        while p:
            result |= self.implements.get(p, set())
            p = self.parents.get(p)
        return result

    def lookup(self, name, cur_ns):
        if "." not in name:
            name = cur_ns + "." + name
        return self.types.get(name)


class Converter:
    def __init__(self, table, root, csns, library):
        self.table = table
        self.root = root
        self.nsel = root.find(T("namespace"))
        self.girns = self.nsel.get("name")
        self.csns = csns
        self.library = library
        self.symprefix = (self.nsel.get(CA("symbol-prefixes")) or "").split(",")[0]
        self.idprefix = (self.nsel.get(CA("identifier-prefixes")) or "").split(",")[0]

    # ------------------------------------------------------------------ types

    def resolve_name(self, name, pointer=True):
        """Resolve a GIR type name into a gapi C type."""
        if name in FUNDAMENTALS:
            return FUNDAMENTALS[name]
        full = name if "." in name else self.girns + "." + name
        if full in CONTAINERS:
            return CONTAINERS[full]
        if full in ("GObject.Value",):
            return "GValue*" if pointer else "GValue"
        r = self.table.lookup(name, self.girns)
        if not r:
            return "gpointer"
        ctype, kind = r
        if kind.startswith("alias:"):
            target = kind[6:]
            return ctype or self.resolve_name(target, pointer)
        if kind in ("class", "interface", "record", "union"):
            return ctype + ("*" if pointer else "")
        return ctype

    def foreign_alias(self, name):
        """Target C type of an alias declared in another namespace, else None."""
        if not name or "." not in name or name.startswith(self.girns + "."):
            return None
        r = self.table.lookup(name, self.girns)
        if not r or not r[1].startswith("alias:"):
            return None
        target = r[1][6:]
        return FUNDAMENTALS.get(target, target if target in FUNDAMENTALS.values() else None)

    def kind_of(self, name):
        if not name:
            return None
        if name in FUNDAMENTALS:
            return "fundamental"
        r = self.table.lookup(name, self.girns)
        return r[1] if r else None

    def type_of(self, holder, pointer=True):
        """holder: <parameter>, <return-value>, <property>, <field>.
        Returns (ctype, extra_attrs)."""
        attrs = {}
        t = holder.find(T("type"))
        a = holder.find(T("array"))
        if holder.find(T("varargs")) is not None:
            return None, {"ellipsis": "true"}
        if a is not None:
            elt = a.find(T("type"))
            ct = a.get(CA("type"))
            ename = a.get("name")
            if ename in ("GLib.Array", "GLib.PtrArray", "GLib.ByteArray"):
                return CONTAINERS[ename], attrs
            if ename == "GLib.Bytes":
                return "GBytes*", attrs
            if ct:
                ct = norm_ctype(ct)
            else:
                if elt is not None:
                    inner = elt.get(CA("type"))
                    inner = norm_ctype(inner) if inner else self.resolve_name(elt.get("name"))
                else:
                    inner = "gpointer"
                ct = inner + "*"
            attrs["array"] = "true"
            if a.get("zero-terminated") == "1" or (a.get("length") is None and a.get("fixed-size") is None
                                                    and a.get("zero-terminated") != "0"):
                attrs["null_term_array"] = "true"
            if a.get("length") is not None:
                attrs["_length"] = a.get("length")
            if a.get("fixed-size") is not None:
                attrs["array_len"] = a.get("fixed-size")
            return ct, attrs
        if t is None:
            return "gpointer", attrs
        name = t.get("name")
        ct = t.get(CA("type"))
        alias = self.foreign_alias(name)
        if alias and ct and "*" not in ct:
            # e.g. GLib.TimeSpan (GTimeSpan) -> gint64; the dependency bindings
            # do not know about most foreign aliases.
            ct = alias
        elif ct:
            ct = norm_ctype(ct)
            if ct in ("GList*", "GSList*", "const-GList*", "const-GSList*") or name in ("GLib.List", "GLib.SList"):
                sub = t.find(T("type"))
                if sub is not None and sub.get("name"):
                    attrs["element_type"] = self.resolve_name(sub.get("name"))
        else:
            ct = self.resolve_name(name, pointer) if name else "gpointer"
            if name in ("GLib.List", "GLib.SList"):
                sub = t.find(T("type"))
                if sub is not None and sub.get("name"):
                    attrs["element_type"] = self.resolve_name(sub.get("name"))
        return ct, attrs

    # -------------------------------------------------------------- helpers

    @staticmethod
    def deprecated(el, out):
        if el.get("deprecated") == "1":
            out.set("deprecated", "true")

    def method_name(self, fn, owner_prefix):
        cid = fn.get(CA("identifier"))
        if cid and owner_prefix and cid.startswith(owner_prefix):
            return pascal(cid[len(owner_prefix):])
        return pascal(fn.get("name"))

    def return_type(self, fn, out):
        rv = fn.find(T("return-value"))
        rt = ET.SubElement(out, "return-type")
        if rv is None:
            rt.set("type", "void")
            return rt
        ct, attrs = self.type_of(rv)
        rt.set("type", ct or "void")
        transfer = rv.get("transfer-ownership", "none")
        if transfer in ("full", "container") and ct not in ("void",):
            rt.set("owned", "true")
            if "element_type" in attrs:
                rt.set("elements_owned", "true" if transfer == "full" else "false")
        elif "element_type" in attrs:
            rt.set("owned", "false")
            rt.set("elements_owned", "false")
        if "element_type" in attrs:
            rt.set("element_type", attrs["element_type"])
        if attrs.get("array"):
            if attrs.get("null_term_array"):
                rt.set("array", "true")
                rt.set("null_term_array", "true")
            else:
                # GapiCodegen can only marshal counted return arrays for callbacks;
                # expose them as raw pointers and let the caller marshal them.
                rt.set("type", "gpointer")
                rt.attrib.pop("owned", None)
        return rt

    def parameters(self, fn, out, signal=False, add_error=True, pointer=True):
        pel = fn.find(T("parameters"))
        params = pel.findall(T("parameter")) if pel is not None else []
        throws = fn.get("throws") == "1"
        if not params and not throws:
            if signal:
                ET.SubElement(out, "parameters")
            return
        ps = ET.SubElement(out, "parameters")
        # Parameters that carry user data / destroy notifies for a callback parameter
        cb_aux = set()
        for p in params:
            t = p.find(T("type"))
            if t is not None and self.kind_of(t.get("name")) == "callback" and t.get("name") != "GLib.DestroyNotify":
                for a in ("closure", "destroy"):
                    if p.get(a) is not None:
                        cb_aux.add(int(p.get(a)))
        for i, p in enumerate(params):
            ct, attrs = self.type_of(p, pointer)
            pe = ET.SubElement(ps, "parameter")
            if attrs.get("ellipsis"):
                pe.set("ellipsis", "true")
                continue
            if signal and ct == "gchar*":
                ct = "const-gchar*"
            pe.set("type", ct)
            pe.set("name", p.get("name") or "p%d" % i)
            direction = p.get("direction", "in")
            if direction == "out":
                pe.set("pass_as", "out")
            elif direction == "inout":
                pe.set("pass_as", "ref")
            if p.get("transfer-ownership") == "full" and direction == "in":
                pe.set("owned", "true")
            t = p.find(T("type"))
            is_cb = t is not None and self.kind_of(t.get("name")) == "callback" \
                and t.get("name") != "GLib.DestroyNotify" and i not in cb_aux
            if (p.get("nullable") == "1" or p.get("allow-none") == "1") and i not in cb_aux:
                pe.set("allow-none", "1")
            if is_cb:
                scope = p.get("scope")
                if scope == "forever":
                    scope = "notified" if p.get("destroy") is not None else "async"
                if scope:
                    pe.set("scope", scope)
                if p.get("closure") is not None:
                    pe.set("closure", p.get("closure"))
                if p.get("destroy") is not None:
                    pe.set("destroy", p.get("destroy"))
            if attrs.get("array"):
                pe.set("array", "true")
                if attrs.get("null_term_array"):
                    pe.set("null_term_array", "true")
            if "array_len" in attrs:
                pe.set("array_len", attrs["array_len"])
            if "element_type" in attrs:
                pe.set("element_type", attrs["element_type"])
        if throws and add_error:
            pe = ET.SubElement(ps, "parameter")
            pe.set("type", "GError**")
            pe.set("name", "error")

    def function(self, fn, parent, tag, owner_prefix, shared=False):
        if fn.get("moved-to"):
            return None
        m = ET.SubElement(parent, tag)
        if tag != "constructor":
            m.set("name", self.method_name(fn, owner_prefix))
        m.set("cname", fn.get(CA("identifier")))
        if shared:
            m.set("shared", "true")
        self.deprecated(fn, m)
        if tag != "constructor":
            self.return_type(fn, m)
        self.parameters(fn, m)
        return m

    def callback(self, cb, parent, tag="callback", name=None, cname=None):
        m = ET.SubElement(parent, tag)
        if name:
            m.set("name", name)
        m.set("cname", cname or cb.get(CA("type")))
        self.return_type(cb, m)
        self.parameters(cb, m)
        return m

    def property_type(self, prop):
        ct, attrs = self.type_of(prop, pointer=False)
        if attrs.get("array"):
            t = prop.find(T("array") + "/" + T("type"))
            if t is not None and t.get("name") in ("utf8", "filename"):
                return "GStrv"
            return "gpointer"
        if ct.startswith("const-"):
            ct = ct[6:]
        if ct in ("gchar*", "char*"):
            return "gchar*"
        if ct.endswith("*"):
            base = ct.rstrip("*")
            # Objects, boxed and structs are written without the pointer in gapi properties
            t = prop.find(T("type"))
            if t is not None and self.kind_of(t.get("name")) in ("class", "interface", "record", "union"):
                return base
        return ct

    def properties(self, el, out):
        prefix = self.owner_prefix(el)
        # A method such as webkit_web_view_is_loading() is turned into an "IsLoading"
        # property by the code generator; skip the GObject property of the same name.
        method_names = {self.method_name(m, prefix) for m in el.findall(T("method"))}
        for prop in el.findall(T("property")):
            if prop.get("private") == "1":
                continue
            if pascal(prop.get("name")) in method_names:
                continue
            pe = ET.SubElement(out, "property")
            pe.set("name", pascal(prop.get("name")))
            pe.set("cname", prop.get("name"))
            pe.set("type", self.property_type(prop))
            if prop.get("readable", "1") != "0":
                pe.set("readable", "true")
            if prop.get("writable") == "1":
                pe.set("writeable", "true")
            if prop.get("construct") == "1":
                pe.set("construct", "true")
            if prop.get("construct-only") == "1":
                pe.set("construct-only", "true")
            self.deprecated(prop, pe)

    def signals(self, el, out, vm_fields):
        for sig in el.findall(GA("signal")):
            se = ET.SubElement(out, "signal")
            se.set("name", pascal(sig.get("name")))
            se.set("cname", sig.get("name"))
            se.set("when", (sig.get("when") or "last").upper())
            fname = sig.get("name").replace("-", "_")
            if fname in vm_fields:
                se.set("field_name", fname)
            self.deprecated(sig, se)
            self.return_type(sig, se)
            self.parameters(sig, se, signal=True)

    def class_struct(self, el, out, signal_names, iface=False):
        """Emit the class/iface struct; returns the set of virtual method names."""
        sname = el.get(GA("type-struct"))
        vms = set()
        if not sname:
            return vms, set()
        rec = None
        for r in self.nsel.findall(T("record")):
            if r.get("name") == sname:
                rec = r
                break
        if rec is None:
            return vms, set()
        vm_defs = {v.get("name") for v in el.findall(T("virtual-method"))}
        cs = ET.SubElement(out, "class_struct")
        cs.set("cname", rec.get(CA("type")))
        signal_fields = set()
        for f in rec.findall(T("field")):
            fname = f.get("name")
            cb = f.find(T("callback"))
            if cb is not None:
                if fname in signal_names:
                    ET.SubElement(cs, "method").set("signal_vm", fname)
                    signal_fields.add(fname)
                elif fname in vm_defs:
                    ET.SubElement(cs, "method").set("vm", fname)
                    vms.add(fname)
                else:
                    fe = ET.SubElement(cs, "field")
                    fe.set("name", pascal(fname))
                    fe.set("cname", fname)
                    fe.set("type", "gpointer")
            else:
                ct, attrs = self.type_of(f)
                fe = ET.SubElement(cs, "field")
                fe.set("name", pascal(fname))
                fe.set("cname", fname)
                fe.set("type", ct)
                if "array_len" in attrs:
                    fe.set("array_len", attrs["array_len"])
        return vms, signal_fields

    def virtual_methods(self, el, out, vms):
        for vm in el.findall(T("virtual-method")):
            if vm.get("name") not in vms:
                continue
            ve = ET.SubElement(out, "virtual_method")
            ve.set("name", pascal(vm.get("name")))
            ve.set("cname", vm.get("name"))
            self.return_type(vm, ve)
            self.parameters(vm, ve, signal=True)

    def instance_fields(self, el, out):
        fields = el.findall(T("field"))
        for f in fields[1:]:  # first field is the parent instance
            if f.find(T("callback")) is not None:
                continue
            ct, attrs = self.type_of(f)
            fe = ET.SubElement(out, "field")
            fe.set("name", pascal(f.get("name")))
            fe.set("cname", f.get("name"))
            fe.set("type", ct)
            if "array_len" in attrs:
                fe.set("array_len", attrs["array_len"])

    def owner_prefix(self, el):
        sp = el.get(CA("symbol-prefix"))
        if not sp:
            return None
        return "%s_%s_" % (self.symprefix, sp)

    def members(self, el, out, prefix):
        for ctor in el.findall(T("constructor")):
            self.function(ctor, out, "constructor", prefix)
        for fn in el.findall(T("method")):
            self.function(fn, out, "method", prefix)
        for fn in el.findall(T("function")):
            self.function(fn, out, "method", prefix, shared=True)
        gt = el.get(GA("get-type"))
        if gt and gt != "intern":
            m = ET.SubElement(out, "method")
            m.set("name", "GetType")
            m.set("cname", gt)
            m.set("shared", "true")
            ET.SubElement(m, "return-type").set("type", "GType")

    # ------------------------------------------------------------ elements

    def do_enum(self, el, ns, flags):
        e = ET.SubElement(ns, "enum")
        e.set("name", el.get("name"))
        e.set("cname", el.get(CA("type")))
        e.set("type", "flags" if flags else "enum")
        if el.get(GA("get-type")):
            e.set("gtype", el.get(GA("get-type")))
        self.deprecated(el, e)
        for m in el.findall(T("member")):
            me = ET.SubElement(e, "member")
            me.set("cname", m.get(CA("identifier")))
            me.set("name", pascal(m.get("name")))
            me.set("value", m.get("value"))

    def do_class(self, el, ns):
        o = ET.SubElement(ns, "object")
        o.set("name", el.get("name"))
        o.set("cname", el.get(CA("type")))
        parent = el.get("parent")
        o.set("parent", self.resolve_name(parent, pointer=False) if parent else "GObject")
        self.deprecated(el, o)
        signal_names = {s.get("name").replace("-", "_") for s in el.findall(GA("signal"))}
        vms, signal_fields = self.class_struct(el, o, signal_names)
        self.instance_fields(el, o)
        inherited = self.table.inherited_interfaces(self.girns + "." + el.get("name"))
        impls = [i for i in el.findall(T("implements"))
                 if (i.get("name") if "." in i.get("name") else self.girns + "." + i.get("name")) not in inherited]
        if impls:
            ie = ET.SubElement(o, "implements")
            for i in impls:
                ET.SubElement(ie, "interface").set("cname", self.resolve_name(i.get("name"), pointer=False))
        self.properties(el, o)
        self.signals(el, o, signal_fields)
        self.virtual_methods(el, o, vms)
        self.members(el, o, self.owner_prefix(el))

    def do_interface(self, el, ns):
        o = ET.SubElement(ns, "interface")
        o.set("name", el.get("name"))
        o.set("cname", el.get(CA("type")))
        self.deprecated(el, o)
        signal_names = {s.get("name").replace("-", "_") for s in el.findall(GA("signal"))}
        vms, signal_fields = self.class_struct(el, o, signal_names, iface=True)
        self.properties(el, o)
        self.signals(el, o, signal_fields)
        self.virtual_methods(el, o, vms)
        self.members(el, o, self.owner_prefix(el))

    def do_record(self, el, ns, tag="record"):
        if el.get(GA("is-gtype-struct-for")):
            return
        name = el.get("name")
        ctype = el.get(CA("type"))
        if not ctype:
            return
        fields = [f for f in el.findall(T("field")) if f.get("private") != "1"]
        has_methods = el.find(T("method")) is not None or el.find(T("constructor")) is not None \
            or el.find(T("function")) is not None
        if name.endswith("Private") and not has_methods:
            return
        opaque = not fields or el.get("disguised") == "1" or el.get("opaque") == "1"
        gtype = el.get(GA("get-type"))
        if tag == "union":
            kind = "union"
        else:
            kind = "boxed" if gtype else "struct"
        r = ET.SubElement(ns, kind)
        r.set("name", name)
        r.set("cname", ctype)
        if opaque and kind != "union":
            r.set("opaque", "true")
        self.deprecated(el, r)
        if not opaque:
            for f in el.findall(T("field")):
                cb = f.find(T("callback"))
                if cb is not None:
                    self.callback(cb, r, tag="callback", cname=f.get("name"))
                    continue
                ct, attrs = self.type_of(f)
                fe = ET.SubElement(r, "field")
                fe.set("name", pascal(f.get("name")))
                fe.set("cname", f.get("name"))
                fe.set("type", ct)
                if f.get("private") != "1":
                    fe.set("access", "public")
                    if f.get("writable") == "1":
                        fe.set("writeable", "true")
                if "array_len" in attrs:
                    fe.set("array_len", attrs["array_len"])
                if f.get("bits"):
                    fe.set("bits", f.get("bits"))
        self.members(el, r, self.owner_prefix(el))

    def do_callback(self, el, ns):
        if not el.get(CA("type")):
            return
        self.callback(el, ns, name=el.get("name"))

    def do_alias(self, el, ns):
        t = el.find(T("type"))
        if t is None or not el.get(CA("type")):
            return
        a = ET.SubElement(ns, "alias")
        a.set("name", el.get("name"))
        a.set("cname", el.get(CA("type")))
        a.set("type", norm_ctype(t.get(CA("type")) or self.resolve_name(t.get("name"))))

    def do_global(self, ns):
        fns = self.nsel.findall(T("function"))
        consts = self.nsel.findall(T("constant"))
        if not fns and not consts:
            return
        g = ET.SubElement(ns, "class")
        g.set("name", "Global")
        g.set("cname", "%sGlobal" % self.idprefix)
        for c in consts:
            t = c.find(T("type"))
            ce = ET.SubElement(g, "constant")
            ce.set("name", c.get("name"))
            ce.set("value", c.get("value"))
            ct = t.get(CA("type")) if t is not None else None
            ce.set("ctype", norm_ctype(ct) if ct else self.resolve_name(t.get("name")) if t is not None else "gint")
        for fn in fns:
            self.function(fn, g, "method", self.symprefix + "_", shared=True)

    def convert(self, api):
        ns = ET.SubElement(api, "namespace")
        ns.set("name", self.csns)
        ns.set("library", self.library)
        for el in self.nsel:
            tag = el.tag.split("}")[1]
            if el.get("introspectable") == "0" and tag in ("callback",):
                continue
            if tag == "enumeration":
                self.do_enum(el, ns, False)
            elif tag == "bitfield":
                self.do_enum(el, ns, True)
        for el in self.nsel:
            tag = el.tag.split("}")[1]
            if tag == "callback":
                self.do_callback(el, ns)
            elif tag == "alias":
                self.do_alias(el, ns)
        for el in self.nsel:
            tag = el.tag.split("}")[1]
            if tag == "interface":
                self.do_interface(el, ns)
        for el in self.nsel:
            tag = el.tag.split("}")[1]
            if tag == "class":
                self.do_class(el, ns)
            elif tag == "record":
                self.do_record(el, ns)
            elif tag == "union":
                self.do_record(el, ns, tag="union")
        self.do_global(ns)


def indent(elem, level=0):
    i = "\n" + level * "  "
    if len(elem):
        if not elem.text or not elem.text.strip():
            elem.text = i + "  "
        for child in elem:
            indent(child, level + 1)
        if not child.tail or not child.tail.strip():
            child.tail = i
    if level and (not elem.tail or not elem.tail.strip()):
        elem.tail = i


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gir", action="append", required=True, help="gir-file:CsNamespace:LibraryExpr")
    ap.add_argument("--girdir", action="append", default=[], help="Directory with included GIR files")
    ap.add_argument("-o", "--output", required=True)
    args = ap.parse_args()

    girdirs = args.girdir or ["/usr/share/gir-1.0"]
    table = TypeTable(girdirs)
    specs = []
    for spec in args.gir:
        path, csns, lib = spec.split(":")
        specs.append((path, csns, lib))
        table.load(path)

    api = ET.Element("api")
    api.set("parser_version", "2")
    for path, csns, lib in specs:
        root = ET.parse(path).getroot()
        Converter(table, root, csns, lib).convert(api)

    indent(api)
    with open(args.output, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0"?>\n')
        f.write("<!--\n\n        This file was automatically generated by gir2gapi.py.\n"
                "        Please DO NOT MODIFY THIS FILE, modify .metadata files instead.\n\n-->\n")
        f.write(ET.tostring(api, encoding="unicode"))
        f.write("\n")


if __name__ == "__main__":
    main()
