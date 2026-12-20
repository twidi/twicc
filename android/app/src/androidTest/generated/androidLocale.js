//#region \0rolldown/runtime.js
var e = Object.create, t = Object.defineProperty, n = Object.getOwnPropertyDescriptor, r = Object.getOwnPropertyNames, i = Object.getPrototypeOf, a = Object.prototype.hasOwnProperty, o = (e, t, n) => () => {
	if (n) throw n[0];
	try {
		return e && (t = e(e = 0)), t;
	} catch (e) {
		throw n = [e], e;
	}
}, s = (e, t) => () => (t || (e((t = { exports: {} }).exports, t), e = null), t.exports), c = (e, n) => {
	let r = {};
	for (var i in e) t(r, i, {
		get: e[i],
		enumerable: !0
	});
	return n || t(r, Symbol.toStringTag, { value: "Module" }), r;
}, l = (e, i, o, s) => {
	if (i && typeof i == "object" || typeof i == "function") for (var c = r(i), l = 0, u = c.length, d; l < u; l++) d = c[l], !a.call(e, d) && d !== o && t(e, d, {
		get: ((e) => i[e]).bind(null, d),
		enumerable: !(s = n(i, d)) || s.enumerable
	});
	return e;
}, u = (n, r, o) => (o = n == null ? {} : e(i(n)), l(r || !n || !n.__esModule || !a.call(n, "default") ? t(o, "default", {
	value: n,
	enumerable: !0
}) : o, n));
//#endregion
//#region node_modules/@vue/shared/dist/shared.esm-bundler.js
// @__NO_SIDE_EFFECTS__
function d(e) {
	let t = /* @__PURE__ */ Object.create(null);
	for (let n of e.split(",")) t[n] = 1;
	return (e) => e in t;
}
var f = {}, p = [], m = () => {}, h = () => !1, g = (e) => e.charCodeAt(0) === 111 && e.charCodeAt(1) === 110 && (e.charCodeAt(2) > 122 || e.charCodeAt(2) < 97), _ = (e) => e.startsWith("onUpdate:"), v = Object.assign, y = (e, t) => {
	let n = e.indexOf(t);
	n > -1 && e.splice(n, 1);
}, b = Object.prototype.hasOwnProperty, x = (e, t) => b.call(e, t), S = Array.isArray, C = (e) => ne(e) === "[object Map]", w = (e) => ne(e) === "[object Set]", T = (e) => ne(e) === "[object Date]", E = (e) => ne(e) === "[object RegExp]", D = (e) => typeof e == "function", O = (e) => typeof e == "string", k = (e) => typeof e == "symbol", A = (e) => typeof e == "object" && !!e, ee = (e) => (A(e) || D(e)) && D(e.then) && D(e.catch), te = Object.prototype.toString, ne = (e) => te.call(e), re = (e) => ne(e).slice(8, -1), j = (e) => ne(e) === "[object Object]", ie = (e) => O(e) && e !== "NaN" && e[0] !== "-" && "" + parseInt(e, 10) === e, ae = /* @__PURE__ */ d(",key,ref,ref_for,ref_key,onVnodeBeforeMount,onVnodeMounted,onVnodeBeforeUpdate,onVnodeUpdated,onVnodeBeforeUnmount,onVnodeUnmounted"), oe = (e) => {
	let t = /* @__PURE__ */ Object.create(null);
	return ((n) => t[n] || (t[n] = e(n)));
}, se = /-\w/g, M = oe((e) => e.replace(se, (e) => e.slice(1).toUpperCase())), ce = /\B([A-Z])/g, N = oe((e) => e.replace(ce, "-$1").toLowerCase()), le = oe((e) => e.charAt(0).toUpperCase() + e.slice(1)), ue = oe((e) => e ? `on${le(e)}` : ""), P = (e, t) => !Object.is(e, t), de = (e, ...t) => {
	for (let n = 0; n < e.length; n++) e[n](...t);
}, fe = (e, t, n, r = !1) => {
	Object.defineProperty(e, t, {
		configurable: !0,
		enumerable: !1,
		writable: r,
		value: n
	});
}, pe = (e) => {
	let t = parseFloat(e);
	return isNaN(t) ? e : t;
}, me = (e) => {
	let t = O(e) ? Number(e) : NaN;
	return isNaN(t) ? e : t;
}, he, ge = () => he || (he = typeof globalThis < "u" ? globalThis : typeof self < "u" ? self : typeof window < "u" ? window : typeof global < "u" ? global : {}), _e = /* @__PURE__ */ d("Infinity,undefined,NaN,isFinite,isNaN,parseFloat,parseInt,decodeURI,decodeURIComponent,encodeURI,encodeURIComponent,Math,Number,Date,Array,Object,Boolean,String,RegExp,Map,Set,JSON,Intl,BigInt,console,Error,Symbol");
function ve(e) {
	if (S(e)) {
		let t = {};
		for (let n = 0; n < e.length; n++) {
			let r = e[n], i = O(r) ? F(r) : ve(r);
			if (i) for (let e in i) t[e] = i[e];
		}
		return t;
	}
	if (O(e) || A(e)) return e;
}
var ye = /;(?![^(]*\))/g, be = /:([^]+)/, xe = /"(?:[^"\\]|\\[^])*"|'(?:[^'\\]|\\[^])*'|\\[^]|\/\*[^]*?\*\//g;
function F(e) {
	let t = {};
	return e.replace(xe, (e) => e.startsWith("/*") ? "" : e).split(ye).forEach((e) => {
		if (e) {
			let n = e.split(be);
			n.length > 1 && (t[n[0].trim()] = n[1].trim());
		}
	}), t;
}
function Se(e) {
	if (!e) return "";
	if (O(e)) return e;
	let t = "";
	for (let n in e) {
		let r = e[n];
		if (O(r) || typeof r == "number") {
			let e = n.startsWith("--") ? n : N(n);
			t += `${e}:${r};`;
		}
	}
	return t;
}
function Ce(e) {
	let t = "";
	if (O(e)) t = e;
	else if (S(e)) for (let n = 0; n < e.length; n++) {
		let r = Ce(e[n]);
		r && (t += r + " ");
	}
	else if (A(e)) for (let n in e) e[n] && (t += n + " ");
	return t.trim();
}
function we(e) {
	if (!e) return null;
	let { class: t, style: n } = e;
	return t && !O(t) && (e.class = Ce(t)), n && (e.style = ve(n)), e;
}
var Te = "itemscope,allowfullscreen,formnovalidate,ismap,nomodule,novalidate,readonly", Ee = /* @__PURE__ */ d(Te), De = /* @__PURE__ */ d(Te + ",async,autofocus,autoplay,controls,default,defer,disabled,inert,loop,open,required,reversed,scoped,seamless,checked,muted,multiple,selected");
function Oe(e) {
	return !!e || e === "";
}
var ke = /* @__PURE__ */ d("accept,accept-charset,accesskey,action,align,allow,alt,async,autocapitalize,autocomplete,autofocus,autoplay,background,bgcolor,border,buffered,capture,challenge,charset,checked,cite,class,code,codebase,color,cols,colspan,content,contenteditable,contextmenu,controls,coords,crossorigin,csp,data,datetime,decoding,default,defer,dir,dirname,disabled,download,draggable,dropzone,enctype,enterkeyhint,for,form,formaction,formenctype,formmethod,formnovalidate,formtarget,headers,height,hidden,high,href,hreflang,http-equiv,icon,id,importance,inert,integrity,ismap,itemprop,keytype,kind,label,lang,language,loading,list,loop,low,manifest,max,maxlength,minlength,media,min,multiple,muted,name,novalidate,open,optimum,pattern,ping,placeholder,poster,preload,radiogroup,readonly,referrerpolicy,rel,required,reversed,rows,rowspan,sandbox,scope,scoped,selected,shape,size,sizes,slot,span,spellcheck,src,srcdoc,srclang,srcset,start,step,style,summary,tabindex,target,title,translate,type,usemap,value,width,wrap"), Ae = /* @__PURE__ */ d("xmlns,accent-height,accumulate,additive,alignment-baseline,alphabetic,amplitude,arabic-form,ascent,attributeName,attributeType,azimuth,baseFrequency,baseline-shift,baseProfile,bbox,begin,bias,by,calcMode,cap-height,class,clip,clipPathUnits,clip-path,clip-rule,color,color-interpolation,color-interpolation-filters,color-profile,color-rendering,contentScriptType,contentStyleType,crossorigin,cursor,cx,cy,d,decelerate,descent,diffuseConstant,direction,display,divisor,dominant-baseline,dur,dx,dy,edgeMode,elevation,enable-background,end,exponent,fill,fill-opacity,fill-rule,filter,filterRes,filterUnits,flood-color,flood-opacity,font-family,font-size,font-size-adjust,font-stretch,font-style,font-variant,font-weight,format,from,fr,fx,fy,g1,g2,glyph-name,glyph-orientation-horizontal,glyph-orientation-vertical,glyphRef,gradientTransform,gradientUnits,hanging,height,href,hreflang,horiz-adv-x,horiz-origin-x,id,ideographic,image-rendering,in,in2,intercept,k,k1,k2,k3,k4,kernelMatrix,kernelUnitLength,kerning,keyPoints,keySplines,keyTimes,lang,lengthAdjust,letter-spacing,lighting-color,limitingConeAngle,local,marker-end,marker-mid,marker-start,markerHeight,markerUnits,markerWidth,mask,maskContentUnits,maskUnits,mathematical,max,media,method,min,mode,name,numOctaves,offset,opacity,operator,order,orient,orientation,origin,overflow,overline-position,overline-thickness,panose-1,paint-order,path,pathLength,patternContentUnits,patternTransform,patternUnits,ping,pointer-events,points,pointsAtX,pointsAtY,pointsAtZ,preserveAlpha,preserveAspectRatio,primitiveUnits,r,radius,referrerPolicy,refX,refY,rel,rendering-intent,repeatCount,repeatDur,requiredExtensions,requiredFeatures,restart,result,rotate,rx,ry,scale,seed,shape-rendering,slope,spacing,specularConstant,specularExponent,speed,spreadMethod,startOffset,stdDeviation,stemh,stemv,stitchTiles,stop-color,stop-opacity,strikethrough-position,strikethrough-thickness,string,stroke,stroke-dasharray,stroke-dashoffset,stroke-linecap,stroke-linejoin,stroke-miterlimit,stroke-opacity,stroke-width,style,surfaceScale,systemLanguage,tabindex,tableValues,target,targetX,targetY,text-anchor,text-decoration,text-rendering,textLength,to,transform,transform-origin,type,u1,u2,underline-position,underline-thickness,unicode,unicode-bidi,unicode-range,units-per-em,v-alphabetic,v-hanging,v-ideographic,v-mathematical,values,vector-effect,version,vert-adv-y,vert-origin-x,vert-origin-y,viewBox,viewTarget,visibility,width,widths,word-spacing,writing-mode,x,x-height,x1,x2,xChannelSelector,xlink:actuate,xlink:arcrole,xlink:href,xlink:role,xlink:show,xlink:title,xlink:type,xmlns:xlink,xml:base,xml:lang,xml:space,y,y1,y2,yChannelSelector,z,zoomAndPan");
function je(e) {
	if (e == null) return !1;
	let t = typeof e;
	return t === "string" || t === "number" || t === "boolean";
}
var Me = /[ !"#$%&'()*+,./:;<=>?@[\\\]^`{|}~]/g;
function Ne(e, t) {
	return e.replace(Me, (e) => t ? e === "\"" ? "\\\\\\\"" : `\\\\${e}` : `\\${e}`);
}
function Pe(e, t, n) {
	if (e.length !== t.length) return !1;
	let r = !0;
	for (let i = 0; r && i < e.length; i++) r = Re(e[i], t[i], n);
	return r;
}
function Fe(e, t, n) {
	if (e.size !== t.size) return !1;
	let r = Array.from(t), i = new Uint8Array(r.length);
	for (let t of e) {
		let e = -1;
		for (let a = 0; a < r.length; a++) if (!i[a] && Re(t, r[a], n)) {
			e = a;
			break;
		}
		if (e < 0) return !1;
		i[e] = 1;
	}
	return !0;
}
function Ie(e, t, n) {
	let r = C(e), i = C(t);
	if (r || i || (r = w(e), i = w(t), r || i)) return r && i ? Fe(e, t, n) : !1;
	if (Object.keys(e).length !== Object.keys(t).length) return !1;
	for (let r in e) {
		let i = e.hasOwnProperty(r), a = t.hasOwnProperty(r);
		if (i && !a || !i && a || !Re(e[r], t[r], n)) return !1;
	}
	return String(e) === String(t);
}
function Le(e, t, n, r) {
	n || (n = [/* @__PURE__ */ new Map(), /* @__PURE__ */ new Map()]);
	let [i, a] = n;
	if (i.has(e) || a.has(t)) return i.get(e) === t && a.get(t) === e;
	i.set(e, t), a.set(t, e);
	let o = r(e, t, n);
	return i.delete(e), a.delete(t), o;
}
function Re(e, t, n) {
	if (e === t) return !0;
	let r = T(e), i = T(t);
	return r || i ? r && i ? e.getTime() === t.getTime() : !1 : (r = k(e), i = k(t), r || i ? e === t : (r = S(e), i = S(t), r || i ? r && i ? Le(e, t, n, Pe) : !1 : (r = A(e), i = A(t), r || i ? !r || !i ? !1 : Le(e, t, n, Ie) : String(e) === String(t))));
}
function ze(e, t) {
	return e.findIndex((e) => Re(e, t));
}
var Be = (e) => !!(e && e.__v_isRef === !0), Ve = (e) => O(e) ? e : e == null ? "" : S(e) || A(e) && (e.toString === te || !D(e.toString)) ? Be(e) ? Ve(e.value) : JSON.stringify(e, He, 2) : String(e), He = (e, t) => Be(t) ? He(e, t.value) : C(t) ? { [`Map(${t.size})`]: [...t.entries()].reduce((e, [t, n], r) => (e[Ue(t, r) + " =>"] = n, e), {}) } : w(t) ? { [`Set(${t.size})`]: [...t.values()].map((e) => Ue(e)) } : k(t) ? Ue(t) : A(t) && !S(t) && !j(t) ? String(t) : t, Ue = (e, t = "") => k(e) ? `Symbol(${e.description ?? t})` : e;
function We(e) {
	return e == null ? "initial" : typeof e == "string" ? e === "" ? " " : e : String(e);
}
//#endregion
//#region node_modules/@vue/reactivity/dist/reactivity.esm-bundler.js
var I, Ge = class {
	constructor(e = !1) {
		this.detached = e, this._active = !0, this._on = 0, this.effects = [], this.cleanups = [], this._isPaused = !1, this._warnOnRun = !0, this.__v_skip = !0, !e && I && (I.active ? (this.parent = I, this.index = (I.scopes || (I.scopes = [])).push(this) - 1) : (this._active = !1, this._warnOnRun = !1));
	}
	get active() {
		return this._active;
	}
	pause() {
		if (this._active) {
			this._isPaused = !0;
			let e, t;
			if (this.scopes) {
				let n = this.scopes.slice();
				for (e = 0, t = n.length; e < t; e++) n[e].pause();
			}
			for (e = 0, t = this.effects.length; e < t; e++) this.effects[e].pause();
		}
	}
	resume() {
		if (this._active && this._isPaused) {
			this._isPaused = !1;
			let e, t;
			if (this.scopes) {
				let n = this.scopes.slice();
				for (e = 0, t = n.length; e < t; e++) n[e].resume();
			}
			let n = this.effects.slice();
			for (e = 0, t = n.length; e < t; e++) n[e].resume();
		}
	}
	run(e) {
		if (this._active) {
			let t = I;
			try {
				return I = this, e();
			} finally {
				I = t;
			}
		}
	}
	on() {
		++this._on === 1 && (this.prevScope = I, I = this);
	}
	off() {
		if (this._on > 0 && --this._on === 0) {
			if (I === this) I = this.prevScope;
			else {
				let e = I;
				for (; e;) {
					if (e.prevScope === this) {
						e.prevScope = this.prevScope;
						break;
					}
					e = e.prevScope;
				}
			}
			this.prevScope = void 0;
		}
	}
	stop(e) {
		if (this._active) {
			this._active = !1;
			let t, n;
			for (t = 0, n = this.effects.length; t < n; t++) this.effects[t].stop();
			for (this.effects.length = 0, t = 0, n = this.cleanups.length; t < n; t++) this.cleanups[t]();
			if (this.cleanups.length = 0, this.scopes) {
				let e = this.scopes.slice();
				for (t = 0, n = e.length; t < n; t++) e[t].stop(!0);
				this.scopes.length = 0;
			}
			if (!this.detached && this.parent && !e) {
				let e = this.parent.scopes.pop();
				e && e !== this && (this.parent.scopes[this.index] = e, e.index = this.index);
			}
			this.parent = void 0;
		}
	}
};
function Ke(e) {
	return new Ge(e);
}
function qe() {
	return I;
}
function Je(e, t = !1) {
	I && I.cleanups.push(e);
}
var L, Ye = /* @__PURE__ */ new WeakSet(), Xe = class {
	constructor(e) {
		this.fn = e, this.deps = void 0, this.depsTail = void 0, this.flags = 5, this.next = void 0, this.cleanup = void 0, this.scheduler = void 0, I && (I.active ? I.effects.push(this) : this.flags &= -2);
	}
	pause() {
		this.flags |= 64;
	}
	resume() {
		this.flags & 64 && (this.flags &= -65, Ye.has(this) && (Ye.delete(this), this.trigger()));
	}
	notify() {
		this.flags & 2 && !(this.flags & 32) || this.flags & 8 || et(this);
	}
	run() {
		if (!(this.flags & 1)) return this.fn();
		this.flags |= 2, ht(this), rt(this);
		let e = L, t = dt;
		L = this, dt = !0;
		try {
			return this.fn();
		} finally {
			it(this), L = e, dt = t, this.flags &= -3;
		}
	}
	stop() {
		if (this.flags & 1) {
			for (let e = this.deps; e; e = e.nextDep) st(e);
			this.deps = this.depsTail = void 0, ht(this), this.onStop && this.onStop(), this.flags &= -2;
		}
	}
	trigger() {
		this.flags & 64 ? Ye.add(this) : this.scheduler ? this.scheduler() : this.runIfDirty();
	}
	runIfDirty() {
		at(this) && this.run();
	}
	get dirty() {
		return at(this);
	}
}, Ze = 0, Qe, $e;
function et(e, t = !1) {
	e.flags |= 8, t ? (e.next = $e, $e = e) : (e.next = Qe, Qe = e);
}
function tt() {
	Ze++;
}
function nt() {
	if (--Ze > 0) return;
	if ($e) {
		let e = $e;
		for ($e = void 0; e;) {
			let t = e.next;
			e.next = void 0, e.flags &= -9, e = t;
		}
	}
	let e;
	for (; Qe;) {
		let t = Qe;
		for (Qe = void 0; t;) {
			let n = t.next;
			if (t.next = void 0, t.flags &= -9, t.flags & 1) try {
				t.trigger();
			} catch (t) {
				e || (e = t);
			}
			t = n;
		}
	}
	if (e) throw e;
}
function rt(e) {
	for (let t = e.deps; t; t = t.nextDep) t.version = -1, t.prevActiveLink = t.dep.activeLink, t.dep.activeLink = t;
}
function it(e) {
	let t, n = e.depsTail, r = n;
	for (; r;) {
		let e = r.prevDep;
		r.version === -1 ? (r === n && (n = e), st(r), ct(r)) : t = r, r.dep.activeLink = r.prevActiveLink, r.prevActiveLink = void 0, r = e;
	}
	e.deps = t, e.depsTail = n;
}
function at(e) {
	for (let t = e.deps; t; t = t.nextDep) if (t.dep.version !== t.version || t.dep.computed && (ot(t.dep.computed) || t.dep.version !== t.version)) return !0;
	return !!e._dirty;
}
function ot(e) {
	if (e.flags & 4 && !(e.flags & 16) || (e.flags &= -17, e.globalVersion === gt) || (e.globalVersion = gt, !e.isSSR && e.flags & 128 && (!e.deps && !e._dirty || !at(e)))) return;
	e.flags |= 2;
	let t = e.dep, n = L, r = dt;
	L = e, dt = !0;
	try {
		rt(e);
		let n = e.fn(e._value);
		(t.version === 0 || P(n, e._value)) && (e.flags |= 128, e._value = n, t.version++);
	} catch (e) {
		throw t.version++, e;
	} finally {
		L = n, dt = r, it(e), e.flags &= -3;
	}
}
function st(e, t = !1) {
	let { dep: n, prevSub: r, nextSub: i } = e;
	if (r && (r.nextSub = i, e.prevSub = void 0), i && (i.prevSub = r, e.nextSub = void 0), n.subs === e && (n.subs = r, !r && n.computed)) {
		n.computed.flags &= -5;
		for (let e = n.computed.deps; e; e = e.nextDep) st(e, !0);
	}
	!t && !--n.sc && n.map && n.map.delete(n.key);
}
function ct(e) {
	let { prevDep: t, nextDep: n } = e;
	t && (t.nextDep = n, e.prevDep = void 0), n && (n.prevDep = t, e.nextDep = void 0);
}
function lt(e, t) {
	e.effect instanceof Xe && (e = e.effect.fn);
	let n = new Xe(e);
	t && v(n, t);
	try {
		n.run();
	} catch (e) {
		throw n.stop(), e;
	}
	let r = n.run.bind(n);
	return r.effect = n, r;
}
function ut(e) {
	e.effect.stop();
}
var dt = !0, ft = [];
function pt() {
	ft.push(dt), dt = !1;
}
function mt() {
	let e = ft.pop();
	dt = e === void 0 || e;
}
function ht(e) {
	let { cleanup: t } = e;
	if (e.cleanup = void 0, t) {
		let e = L;
		L = void 0;
		try {
			t();
		} finally {
			L = e;
		}
	}
}
var gt = 0, _t = class {
	constructor(e, t) {
		this.sub = e, this.dep = t, this.version = t.version, this.nextDep = this.prevDep = this.nextSub = this.prevSub = this.prevActiveLink = void 0;
	}
}, vt = class {
	constructor(e) {
		this.computed = e, this.version = 0, this.activeLink = void 0, this.subs = void 0, this.map = void 0, this.key = void 0, this.sc = 0, this.__v_skip = !0;
	}
	track(e) {
		if (!L || !dt || L === this.computed) return;
		let t = this.activeLink;
		if (t === void 0 || t.sub !== L) t = this.activeLink = new _t(L, this), L.deps ? (t.prevDep = L.depsTail, L.depsTail.nextDep = t, L.depsTail = t) : L.deps = L.depsTail = t, yt(t);
		else if (t.version === -1 && (t.version = this.version, t.nextDep)) {
			let e = t.nextDep;
			e.prevDep = t.prevDep, t.prevDep && (t.prevDep.nextDep = e), t.prevDep = L.depsTail, t.nextDep = void 0, L.depsTail.nextDep = t, L.depsTail = t, L.deps === t && (L.deps = e);
		}
		return t;
	}
	trigger(e) {
		this.version++, gt++, this.notify(e);
	}
	notify(e) {
		tt();
		try {
			for (let e = this.subs; e; e = e.prevSub) e.sub.notify() && e.sub.dep.notify();
		} finally {
			nt();
		}
	}
};
function yt(e) {
	if (e.dep.sc++, e.sub.flags & 4) {
		let t = e.dep.computed;
		if (t && !e.dep.subs) {
			t.flags |= 20;
			for (let e = t.deps; e; e = e.nextDep) yt(e);
		}
		let n = e.dep.subs;
		n !== e && (e.prevSub = n, n && (n.nextSub = e)), e.dep.subs = e;
	}
}
var bt = /* @__PURE__ */ new WeakMap(), xt = /* @__PURE__ */ Symbol(""), St = /* @__PURE__ */ Symbol(""), Ct = /* @__PURE__ */ Symbol("");
function wt(e, t, n) {
	if (dt && L) {
		let t = bt.get(e);
		t || bt.set(e, t = /* @__PURE__ */ new Map());
		let r = t.get(n);
		r || (t.set(n, r = new vt()), r.map = t, r.key = n), r.track();
	}
}
function Tt(e, t, n, r, i, a) {
	let o = bt.get(e);
	if (!o) {
		gt++;
		return;
	}
	let s = (e) => {
		e && e.trigger();
	};
	if (tt(), t === "clear") o.forEach(s);
	else {
		let i = S(e), a = i && ie(n);
		if (i && n === "length") {
			let e = Number(r);
			o.forEach((t, n) => {
				(n === "length" || n === Ct || !k(n) && n >= e) && s(t);
			});
		} else switch ((n !== void 0 || o.has(void 0)) && s(o.get(n)), a && s(o.get(Ct)), t) {
			case "add":
				i ? a && s(o.get("length")) : (s(o.get(xt)), C(e) && s(o.get(St)));
				break;
			case "delete":
				i || (s(o.get(xt)), C(e) && s(o.get(St)));
				break;
			case "set": C(e) && s(o.get(xt));
		}
	}
	nt();
}
function Et(e, t) {
	let n = bt.get(e);
	return n && n.get(t);
}
function Dt(e) {
	let t = /* @__PURE__ */ R(e);
	return t === e || (wt(t, "iterate", Ct), /* @__PURE__ */ gn(e)) ? t : /* @__PURE__ */ hn(e) ? /* @__PURE__ */ mn(e) ? t.map((e) => bn(yn(e))) : t.map(bn) : t.map(yn);
}
function Ot(e) {
	return wt(e = /* @__PURE__ */ R(e), "iterate", Ct), e;
}
function kt(e, t) {
	return /* @__PURE__ */ hn(e) ? bn(/* @__PURE__ */ mn(e) ? yn(t) : t) : yn(t);
}
var At = {
	__proto__: null,
	[Symbol.iterator]() {
		return jt(this, Symbol.iterator, (e) => kt(this, e));
	},
	concat(...e) {
		return Dt(this).concat(...e.map((e) => S(e) ? Dt(e) : e));
	},
	entries() {
		return jt(this, "entries", (e) => (e[1] = kt(this, e[1]), e));
	},
	every(e, t) {
		return Nt(this, "every", e, t, void 0, arguments);
	},
	filter(e, t) {
		return Nt(this, "filter", e, t, (e) => e.map((e) => kt(this, e)), arguments);
	},
	find(e, t) {
		return Nt(this, "find", e, t, (e) => kt(this, e), arguments);
	},
	findIndex(e, t) {
		return Nt(this, "findIndex", e, t, void 0, arguments);
	},
	findLast(e, t) {
		return Nt(this, "findLast", e, t, (e) => kt(this, e), arguments);
	},
	findLastIndex(e, t) {
		return Nt(this, "findLastIndex", e, t, void 0, arguments);
	},
	forEach(e, t) {
		return Nt(this, "forEach", e, t, void 0, arguments);
	},
	includes(...e) {
		return Ft(this, "includes", e);
	},
	indexOf(...e) {
		return Ft(this, "indexOf", e);
	},
	join(e) {
		return Dt(this).join(e);
	},
	lastIndexOf(...e) {
		return Ft(this, "lastIndexOf", e);
	},
	map(e, t) {
		return Nt(this, "map", e, t, void 0, arguments);
	},
	pop() {
		return It(this, "pop");
	},
	push(...e) {
		return It(this, "push", e);
	},
	reduce(e, ...t) {
		return Pt(this, "reduce", e, t);
	},
	reduceRight(e, ...t) {
		return Pt(this, "reduceRight", e, t);
	},
	shift() {
		return It(this, "shift");
	},
	some(e, t) {
		return Nt(this, "some", e, t, void 0, arguments);
	},
	splice(...e) {
		return It(this, "splice", e);
	},
	toReversed() {
		return Dt(this).toReversed();
	},
	toSorted(e) {
		return Dt(this).toSorted(e);
	},
	toSpliced(...e) {
		return Dt(this).toSpliced(...e);
	},
	unshift(...e) {
		return It(this, "unshift", e);
	},
	values() {
		return jt(this, "values", (e) => kt(this, e));
	}
};
function jt(e, t, n) {
	let r = Ot(e), i = r[t]();
	return r !== e && !/* @__PURE__ */ gn(e) && (i._next = i.next, i.next = () => {
		let e = i._next();
		return e.done || (e.value = n(e.value)), e;
	}), i;
}
var Mt = Array.prototype;
function Nt(e, t, n, r, i, a) {
	let o = Ot(e), s = o !== e && !/* @__PURE__ */ gn(e), c = o[t];
	if (c !== Mt[t]) {
		let t = c.apply(e, a);
		return s ? yn(t) : t;
	}
	let l = n;
	o !== e && (s ? l = function(t, r) {
		return n.call(this, kt(e, t), r, e);
	} : n.length > 2 && (l = function(t, r) {
		return n.call(this, t, r, e);
	}));
	let u = c.call(o, l, r);
	return s && i ? i(u) : u;
}
function Pt(e, t, n, r) {
	let i = Ot(e), a = i !== e && !/* @__PURE__ */ gn(e), o = n, s = !1;
	i !== e && (a ? (s = r.length === 0, o = function(t, r, i) {
		return s && (s = !1, t = kt(e, t)), n.call(this, t, kt(e, r), i, e);
	}) : n.length > 3 && (o = function(t, r, i) {
		return n.call(this, t, r, i, e);
	}));
	let c = i[t](o, ...r);
	return s ? kt(e, c) : c;
}
function Ft(e, t, n) {
	let r = /* @__PURE__ */ R(e);
	wt(r, "iterate", Ct);
	let i = r[t](...n);
	return (i === -1 || i === !1) && /* @__PURE__ */ _n(n[0]) ? (n[0] = /* @__PURE__ */ R(n[0]), r[t](...n)) : i;
}
function It(e, t, n = []) {
	pt(), tt();
	let r = (/* @__PURE__ */ R(e))[t].apply(e, n);
	return nt(), mt(), r;
}
var Lt = /* @__PURE__ */ d("__proto__,__v_isRef,__isVue"), Rt = new Set(/* @__PURE__ */ Object.getOwnPropertyNames(Symbol).filter((e) => e !== "arguments" && e !== "caller").map((e) => Symbol[e]).filter(k));
function zt(e) {
	k(e) || (e = String(e));
	let t = /* @__PURE__ */ R(this);
	return wt(t, "has", e), t.hasOwnProperty(e);
}
var Bt = class {
	constructor(e = !1, t = !1) {
		this._isReadonly = e, this._isShallow = t;
	}
	get(e, t, n) {
		if (t === "__v_skip") return e.__v_skip;
		let r = this._isReadonly, i = this._isShallow;
		if (t === "__v_isReactive") return !r;
		if (t === "__v_isReadonly") return r;
		if (t === "__v_isShallow") return i;
		if (t === "__v_raw") return n === (r ? i ? sn : on : i ? an : rn).get(e) || Object.getPrototypeOf(e) === Object.getPrototypeOf(n) ? e : void 0;
		let a = S(e);
		if (!r) {
			let e;
			if (a && (e = At[t])) return e;
			if (t === "hasOwnProperty") return zt;
		}
		let o = Reflect.get(e, t, /* @__PURE__ */ z(e) ? e : n);
		if ((k(t) ? Rt.has(t) : Lt(t)) || (r || wt(e, "get", t), i)) return o;
		if (/* @__PURE__ */ z(o)) {
			let e = a && ie(t) ? o : o.value;
			return r && A(e) ? /* @__PURE__ */ dn(e) : e;
		}
		return A(o) ? r ? /* @__PURE__ */ dn(o) : /* @__PURE__ */ ln(o) : o;
	}
}, Vt = class extends Bt {
	constructor(e = !1) {
		super(!1, e);
	}
	set(e, t, n, r) {
		let i = e[t], a = S(e) && ie(t);
		if (!this._isShallow) {
			let e = /* @__PURE__ */ hn(i);
			if (!/* @__PURE__ */ gn(n) && !/* @__PURE__ */ hn(n) && (i = /* @__PURE__ */ R(i), n = /* @__PURE__ */ R(n)), !a && /* @__PURE__ */ z(i) && !/* @__PURE__ */ z(n)) return e || (i.value = n), !0;
		}
		let o = a ? Number(t) < e.length : x(e, t), s = Reflect.set(e, t, n, /* @__PURE__ */ z(e) ? e : r);
		return e === /* @__PURE__ */ R(r) && s && (o ? P(n, i) && Tt(e, "set", t, n, i) : Tt(e, "add", t, n)), s;
	}
	deleteProperty(e, t) {
		let n = x(e, t), r = e[t], i = Reflect.deleteProperty(e, t);
		return i && n && Tt(e, "delete", t, void 0, r), i;
	}
	has(e, t) {
		let n = Reflect.has(e, t);
		return (!k(t) || !Rt.has(t)) && wt(e, "has", t), n;
	}
	ownKeys(e) {
		return wt(e, "iterate", S(e) ? "length" : xt), Reflect.ownKeys(e);
	}
}, Ht = class extends Bt {
	constructor(e = !1) {
		super(!0, e);
	}
	set(e, t) {
		return !0;
	}
	deleteProperty(e, t) {
		return !0;
	}
}, Ut = /* @__PURE__ */ new Vt(), Wt = /* @__PURE__ */ new Ht(), Gt = /* @__PURE__ */ new Vt(!0), Kt = /* @__PURE__ */ new Ht(!0), qt = (e) => e, Jt = (e) => Reflect.getPrototypeOf(e);
function Yt(e, t, n) {
	return function(...r) {
		let i = this.__v_raw, a = /* @__PURE__ */ R(i), o = C(a), s = e === "entries" || e === Symbol.iterator && o, c = e === "keys" && o, l = i[e](...r), u = n ? qt : t ? bn : yn;
		return !t && wt(a, "iterate", c ? St : xt), v(Object.create(l), { next() {
			let { value: e, done: t } = l.next();
			return t ? {
				value: e,
				done: t
			} : {
				value: s ? [u(e[0]), u(e[1])] : u(e),
				done: t
			};
		} });
	};
}
function Xt(e) {
	return function(...t) {
		return e === "delete" ? !1 : e === "clear" ? void 0 : this;
	};
}
function Zt(e, t) {
	let n = {
		get(n) {
			let r = this.__v_raw, i = /* @__PURE__ */ R(r), a = /* @__PURE__ */ R(n);
			e || (P(n, a) && wt(i, "get", n), wt(i, "get", a));
			let { has: o } = Jt(i), s = t ? qt : e ? bn : yn;
			if (o.call(i, n)) return s(r.get(n));
			if (o.call(i, a)) return s(r.get(a));
			r !== i && r.get(n);
		},
		get size() {
			let t = this.__v_raw;
			return !e && wt(/* @__PURE__ */ R(t), "iterate", xt), t.size;
		},
		has(t) {
			let n = this.__v_raw, r = /* @__PURE__ */ R(n), i = /* @__PURE__ */ R(t);
			return e || (P(t, i) && wt(r, "has", t), wt(r, "has", i)), t === i ? n.has(t) : n.has(t) || n.has(i);
		},
		forEach(n, r) {
			let i = this, a = i.__v_raw, o = /* @__PURE__ */ R(a), s = t ? qt : e ? bn : yn;
			return !e && wt(o, "iterate", xt), a.forEach((e, t) => n.call(r, s(e), s(t), i));
		}
	};
	return v(n, e ? {
		add: Xt("add"),
		set: Xt("set"),
		delete: Xt("delete"),
		clear: Xt("clear")
	} : {
		add(e) {
			let n = /* @__PURE__ */ R(this), r = Jt(n), i = /* @__PURE__ */ R(e), a = !t && !/* @__PURE__ */ gn(e) && !/* @__PURE__ */ hn(e) ? i : e;
			return r.has.call(n, a) || P(e, a) && r.has.call(n, e) || P(i, a) && r.has.call(n, i) || (n.add(a), Tt(n, "add", a, a)), this;
		},
		set(e, n) {
			!t && !/* @__PURE__ */ gn(n) && !/* @__PURE__ */ hn(n) && (n = /* @__PURE__ */ R(n));
			let r = /* @__PURE__ */ R(this), { has: i, get: a } = Jt(r), o = i.call(r, e);
			o || (e = /* @__PURE__ */ R(e), o = i.call(r, e));
			let s = a.call(r, e);
			return r.set(e, n), o ? P(n, s) && Tt(r, "set", e, n, s) : Tt(r, "add", e, n), this;
		},
		delete(e) {
			let t = /* @__PURE__ */ R(this), { has: n, get: r } = Jt(t), i = n.call(t, e);
			i || (e = /* @__PURE__ */ R(e), i = n.call(t, e));
			let a = r ? r.call(t, e) : void 0, o = t.delete(e);
			return i && Tt(t, "delete", e, void 0, a), o;
		},
		clear() {
			let e = /* @__PURE__ */ R(this), t = e.size !== 0, n = e.clear();
			return t && Tt(e, "clear", void 0, void 0, void 0), n;
		}
	}), [
		"keys",
		"values",
		"entries",
		Symbol.iterator
	].forEach((r) => {
		n[r] = Yt(r, e, t);
	}), n;
}
function Qt(e, t) {
	let n = Zt(e, t);
	return (t, r, i) => r === "__v_isReactive" ? !e : r === "__v_isReadonly" ? e : r === "__v_raw" ? t : Reflect.get(x(n, r) && r in t ? n : t, r, i);
}
var $t = { get: /* @__PURE__ */ Qt(!1, !1) }, en = { get: /* @__PURE__ */ Qt(!1, !0) }, tn = { get: /* @__PURE__ */ Qt(!0, !1) }, nn = { get: /* @__PURE__ */ Qt(!0, !0) }, rn = /* @__PURE__ */ new WeakMap(), an = /* @__PURE__ */ new WeakMap(), on = /* @__PURE__ */ new WeakMap(), sn = /* @__PURE__ */ new WeakMap();
function cn(e) {
	switch (e) {
		case "Object":
		case "Array": return 1;
		case "Map":
		case "Set":
		case "WeakMap":
		case "WeakSet": return 2;
		default: return 0;
	}
}
// @__NO_SIDE_EFFECTS__
function ln(e) {
	return /* @__PURE__ */ hn(e) ? e : pn(e, !1, Ut, $t, rn);
}
// @__NO_SIDE_EFFECTS__
function un(e) {
	return pn(e, !1, Gt, en, an);
}
// @__NO_SIDE_EFFECTS__
function dn(e) {
	return pn(e, !0, Wt, tn, on);
}
// @__NO_SIDE_EFFECTS__
function fn(e) {
	return pn(e, !0, Kt, nn, sn);
}
function pn(e, t, n, r, i) {
	if (!A(e) || e.__v_raw && !(t && e.__v_isReactive) || e.__v_skip || !Object.isExtensible(e)) return e;
	let a = i.get(e);
	if (a) return a;
	let o = cn(re(e));
	if (o === 0) return e;
	let s = new Proxy(e, o === 2 ? r : n);
	return i.set(e, s), s;
}
// @__NO_SIDE_EFFECTS__
function mn(e) {
	return /* @__PURE__ */ hn(e) ? /* @__PURE__ */ mn(e.__v_raw) : !!(e && e.__v_isReactive);
}
// @__NO_SIDE_EFFECTS__
function hn(e) {
	return !!(e && e.__v_isReadonly);
}
// @__NO_SIDE_EFFECTS__
function gn(e) {
	return !!(e && e.__v_isShallow);
}
// @__NO_SIDE_EFFECTS__
function _n(e) {
	return e ? !!e.__v_raw : !1;
}
// @__NO_SIDE_EFFECTS__
function R(e) {
	let t = e && e.__v_raw;
	return t ? /* @__PURE__ */ R(t) : e;
}
function vn(e) {
	return !x(e, "__v_skip") && Object.isExtensible(e) && fe(e, "__v_skip", !0), e;
}
var yn = (e) => A(e) ? /* @__PURE__ */ ln(e) : e, bn = (e) => A(e) ? /* @__PURE__ */ dn(e) : e;
// @__NO_SIDE_EFFECTS__
function z(e) {
	return e ? e.__v_isRef === !0 : !1;
}
// @__NO_SIDE_EFFECTS__
function xn(e) {
	return Cn(e, !1);
}
// @__NO_SIDE_EFFECTS__
function Sn(e) {
	return Cn(e, !0);
}
function Cn(e, t) {
	return /* @__PURE__ */ z(e) ? e : new wn(e, t);
}
var wn = class {
	constructor(e, t) {
		this.dep = new vt(), this.__v_isRef = !0, this.__v_isShallow = !1, this._rawValue = t ? e : /* @__PURE__ */ R(e), this._value = t ? e : yn(e), this.__v_isShallow = t;
	}
	get value() {
		return this.dep.track(), this._value;
	}
	set value(e) {
		let t = this._rawValue, n = this.__v_isShallow || /* @__PURE__ */ gn(e) || /* @__PURE__ */ hn(e);
		e = n ? e : /* @__PURE__ */ R(e), P(e, t) && (this._rawValue = e, this._value = n ? e : yn(e), this.dep.trigger());
	}
};
function Tn(e) {
	e.dep && e.dep.trigger();
}
function En(e) {
	return /* @__PURE__ */ z(e) ? e.value : e;
}
function Dn(e) {
	return D(e) ? e() : En(e);
}
var On = {
	get: (e, t, n) => t === "__v_raw" ? e : En(Reflect.get(e, t, n)),
	set: (e, t, n, r) => {
		let i = e[t];
		return /* @__PURE__ */ z(i) && !/* @__PURE__ */ z(n) ? (i.value = n, !0) : Reflect.set(e, t, n, r);
	}
};
function kn(e) {
	return /* @__PURE__ */ mn(e) ? e : new Proxy(e, On);
}
var An = class {
	constructor(e) {
		this.__v_isRef = !0, this._value = void 0;
		let t = this.dep = new vt(), { get: n, set: r } = e(t.track.bind(t), t.trigger.bind(t));
		this._get = n, this._set = r;
	}
	get value() {
		return this._value = this._get();
	}
	set value(e) {
		this._set(e);
	}
};
function jn(e) {
	return new An(e);
}
// @__NO_SIDE_EFFECTS__
function Mn(e) {
	let t = S(e) ? Array(e.length) : {};
	for (let n in e) t[n] = In(e, n);
	return t;
}
var Nn = class {
	constructor(e, t, n) {
		this._object = e, this._defaultValue = n, this.__v_isRef = !0, this._value = void 0, this._key = k(t) ? t : String(t), this._raw = /* @__PURE__ */ R(e);
		let r = !0, i = e;
		if (!S(e) || k(this._key) || !ie(this._key)) do
			r = !/* @__PURE__ */ _n(i) || /* @__PURE__ */ gn(i);
		while (r && (i = i.__v_raw));
		this._shallow = r;
	}
	get value() {
		let e = this._object[this._key];
		return this._shallow && (e = En(e)), this._value = e === void 0 ? this._defaultValue : e;
	}
	set value(e) {
		if (this._shallow && /* @__PURE__ */ z(this._raw[this._key])) {
			let t = this._object[this._key];
			if (/* @__PURE__ */ z(t)) {
				t.value = e;
				return;
			}
		}
		this._object[this._key] = e;
	}
	get dep() {
		return Et(this._raw, this._key);
	}
}, Pn = class {
	constructor(e) {
		this._getter = e, this.__v_isRef = !0, this.__v_isReadonly = !0, this._value = void 0;
	}
	get value() {
		return this._value = this._getter();
	}
};
// @__NO_SIDE_EFFECTS__
function Fn(e, t, n) {
	return /* @__PURE__ */ z(e) ? e : D(e) ? new Pn(e) : A(e) && arguments.length > 1 ? In(e, t, n) : /* @__PURE__ */ xn(e);
}
function In(e, t, n) {
	return new Nn(e, t, n);
}
var Ln = class {
	constructor(e, t, n) {
		this.fn = e, this.setter = t, this._value = void 0, this.dep = new vt(this), this.__v_isRef = !0, this.deps = void 0, this.depsTail = void 0, this.flags = 16, this.globalVersion = gt - 1, this.next = void 0, this.effect = this, this.__v_isReadonly = !t, this.isSSR = n;
	}
	notify() {
		if (this.flags |= 16, !(this.flags & 8) && L !== this) return et(this, !0), !0;
	}
	get value() {
		let e = this.dep.track();
		return ot(this), e && (e.version = this.dep.version), this._value;
	}
	set value(e) {
		this.setter && this.setter(e);
	}
};
// @__NO_SIDE_EFFECTS__
function Rn(e, t, n = !1) {
	let r, i;
	return D(e) ? r = e : (r = e.get, i = e.set), new Ln(r, i, n);
}
var zn = {
	GET: "get",
	HAS: "has",
	ITERATE: "iterate"
}, Bn = {
	SET: "set",
	ADD: "add",
	DELETE: "delete",
	CLEAR: "clear"
}, Vn = {}, Hn = /* @__PURE__ */ new WeakMap(), Un = void 0;
function Wn() {
	return Un;
}
function Gn(e, t = !1, n = Un) {
	if (n) {
		let t = Hn.get(n);
		t || Hn.set(n, t = []), t.push(e);
	}
}
function Kn(e, t, n = f) {
	let { immediate: r, deep: i, once: a, scheduler: o, augmentJob: s, call: c } = n, l = (e) => i ? e : /* @__PURE__ */ gn(e) || i === !1 || i === 0 ? qn(e, 1) : qn(e), u, d, p, h, g = !1, _ = !1;
	if (/* @__PURE__ */ z(e) ? (d = () => e.value, g = /* @__PURE__ */ gn(e)) : /* @__PURE__ */ mn(e) ? (d = () => l(e), g = !0) : S(e) ? (_ = !0, g = e.some((e) => /* @__PURE__ */ mn(e) || /* @__PURE__ */ gn(e)), d = () => e.map((e) => {
		if (/* @__PURE__ */ z(e)) return e.value;
		if (/* @__PURE__ */ mn(e)) return l(e);
		if (D(e)) return c ? c(e, 2) : e();
	})) : d = D(e) ? t ? c ? () => c(e, 2) : e : () => {
		if (p) {
			pt();
			try {
				p();
			} finally {
				mt();
			}
		}
		let t = Un;
		Un = u;
		try {
			return c ? c(e, 3, [h]) : e(h);
		} finally {
			Un = t;
		}
	} : m, t && i) {
		let e = d, t = i === !0 ? Infinity : i;
		d = () => qn(e(), t);
	}
	let v = qe(), b = () => {
		u.stop(), v && v.active && y(v.effects, u);
	};
	if (a && t) {
		let e = t;
		t = (...t) => {
			let n = e(...t);
			return b(), n;
		};
	}
	let x = _ ? Array(e.length).fill(Vn) : Vn, C = (e) => {
		if (u.flags & 1 && (u.dirty || e)) {
			if (t) {
				let n = u.run();
				if (e || i || g || (_ ? n.some((e, t) => P(e, x[t])) : P(n, x))) {
					p && p();
					let e = Un;
					Un = u;
					try {
						let e = [
							n,
							x === Vn ? void 0 : _ && x[0] === Vn ? [] : x,
							h
						];
						x = n, c ? c(t, 3, e) : t(...e);
					} finally {
						Un = e;
					}
				}
			} else u.run();
		}
	};
	return s && s(C), u = new Xe(d), u.scheduler = o ? () => o(C, !1) : C, h = (e) => Gn(e, !1, u), p = u.onStop = () => {
		let e = Hn.get(u);
		if (e) {
			if (c) c(e, 4);
			else for (let t of e) t();
			Hn.delete(u);
		}
	}, t ? r ? C(!0) : x = u.run() : o ? o(C.bind(null, !0), !0) : u.run(), b.pause = u.pause.bind(u), b.resume = u.resume.bind(u), b.stop = b, b;
}
function qn(e, t = Infinity, n) {
	if (t <= 0 || !A(e) || e.__v_skip || (n = n || /* @__PURE__ */ new Map(), (n.get(e) || 0) >= t)) return e;
	if (n.set(e, t), t--, /* @__PURE__ */ z(e)) qn(e.value, t, n);
	else if (S(e)) for (let r = 0; r < e.length; r++) qn(e[r], t, n);
	else if (w(e) || C(e)) e.forEach((e) => {
		qn(e, t, n);
	});
	else if (j(e)) {
		for (let r in e) qn(e[r], t, n);
		for (let r of Object.getOwnPropertySymbols(e)) Object.prototype.propertyIsEnumerable.call(e, r) && qn(e[r], t, n);
	}
	return e;
}
//#endregion
//#region node_modules/@vue/runtime-core/dist/runtime-core.esm-bundler.js
var Jn = [];
function Yn(e) {
	Jn.push(e);
}
function Xn() {
	Jn.pop();
}
var Zn = !1;
function Qn(e, ...t) {
	if (Zn) return;
	Zn = !0, pt();
	let n = Jn.length ? Jn[Jn.length - 1].component : null, r = n && n.appContext.config.warnHandler, i = $n();
	if (r) sr(r, n, 11, [
		e + t.map((e) => e.toString?.call(e) ?? JSON.stringify(e)).join(""),
		n && n.proxy,
		i.map(({ vnode: e }) => `at <${Gc(n, e.type)}>`).join("\n"),
		i
	]);
	else {
		let n = [`[Vue warn]: ${e}`, ...t];
		i.length && n.push("\n", ...er(i)), console.warn(...n);
	}
	mt(), Zn = !1;
}
function $n() {
	let e = Jn[Jn.length - 1];
	if (!e) return [];
	let t = [];
	for (; e;) {
		let n = t[0];
		n && n.vnode === e ? n.recurseCount++ : t.push({
			vnode: e,
			recurseCount: 0
		});
		let r = e.component && e.component.parent;
		e = r && r.vnode;
	}
	return t;
}
function er(e) {
	let t = [];
	return e.forEach((e, n) => {
		t.push(...n === 0 ? [] : ["\n"], ...tr(e));
	}), t;
}
function tr({ vnode: e, recurseCount: t }) {
	let n = t > 0 ? `... (${t} recursive calls)` : "", r = e.component ? e.component.parent == null : !1, i = ` at <${Gc(e.component, e.type, r)}`, a = ">" + n;
	return e.props ? [
		i,
		...nr(e.props),
		a
	] : [i + a];
}
function nr(e) {
	let t = [], n = Object.keys(e);
	return n.slice(0, 3).forEach((n) => {
		t.push(...rr(n, e[n]));
	}), n.length > 3 && t.push(" ..."), t;
}
function rr(e, t, n) {
	return O(t) ? (t = JSON.stringify(t), n ? t : [`${e}=${t}`]) : typeof t == "number" || typeof t == "boolean" || t == null ? n ? t : [`${e}=${t}`] : /* @__PURE__ */ z(t) ? (t = rr(e, /* @__PURE__ */ R(t.value), !0), n ? t : [
		`${e}=Ref<`,
		t,
		">"
	]) : D(t) ? [`${e}=fn${t.name ? `<${t.name}>` : ""}`] : (t = /* @__PURE__ */ R(t), n ? t : [`${e}=`, t]);
}
function ir(e, t) {}
var ar = {
	SETUP_FUNCTION: 0,
	0: "SETUP_FUNCTION",
	RENDER_FUNCTION: 1,
	1: "RENDER_FUNCTION",
	NATIVE_EVENT_HANDLER: 5,
	5: "NATIVE_EVENT_HANDLER",
	COMPONENT_EVENT_HANDLER: 6,
	6: "COMPONENT_EVENT_HANDLER",
	VNODE_HOOK: 7,
	7: "VNODE_HOOK",
	DIRECTIVE_HOOK: 8,
	8: "DIRECTIVE_HOOK",
	TRANSITION_HOOK: 9,
	9: "TRANSITION_HOOK",
	APP_ERROR_HANDLER: 10,
	10: "APP_ERROR_HANDLER",
	APP_WARN_HANDLER: 11,
	11: "APP_WARN_HANDLER",
	FUNCTION_REF: 12,
	12: "FUNCTION_REF",
	ASYNC_COMPONENT_LOADER: 13,
	13: "ASYNC_COMPONENT_LOADER",
	SCHEDULER: 14,
	14: "SCHEDULER",
	COMPONENT_UPDATE: 15,
	15: "COMPONENT_UPDATE",
	APP_UNMOUNT_CLEANUP: 16,
	16: "APP_UNMOUNT_CLEANUP"
}, or = {
	sp: "serverPrefetch hook",
	bc: "beforeCreate hook",
	c: "created hook",
	bm: "beforeMount hook",
	m: "mounted hook",
	bu: "beforeUpdate hook",
	u: "updated",
	bum: "beforeUnmount hook",
	um: "unmounted hook",
	a: "activated hook",
	da: "deactivated hook",
	ec: "errorCaptured hook",
	rtc: "renderTracked hook",
	rtg: "renderTriggered hook",
	0: "setup function",
	1: "render function",
	2: "watcher getter",
	3: "watcher callback",
	4: "watcher cleanup function",
	5: "native event handler",
	6: "component event handler",
	7: "vnode hook",
	8: "directive hook",
	9: "transition hook",
	10: "app errorHandler",
	11: "app warnHandler",
	12: "ref function",
	13: "async component loader",
	14: "scheduler flush",
	15: "component update",
	16: "app unmount cleanup function"
};
function sr(e, t, n, r) {
	try {
		return r ? e(...r) : e();
	} catch (e) {
		lr(e, t, n);
	}
}
function cr(e, t, n, r) {
	if (D(e)) {
		let i = sr(e, t, n, r);
		return i && ee(i) && i.catch((e) => {
			lr(e, t, n);
		}), i;
	}
	if (S(e)) {
		let i = [];
		for (let a = 0; a < e.length; a++) i.push(cr(e[a], t, n, r));
		return i;
	}
}
function lr(e, t, n, r = !0) {
	let i = t ? t.vnode : null, { errorHandler: a, throwUnhandledErrorInProduction: o } = t && t.appContext.config || f;
	if (t) {
		let r = t.parent, i = t.proxy, o = `https://vuejs.org/error-reference/#runtime-${n}`;
		for (; r;) {
			let t = r.ec;
			if (t) {
				for (let n = 0; n < t.length; n++) if (t[n](e, i, o) === !1) return;
			}
			r = r.parent;
		}
		if (a) {
			pt(), sr(a, null, 10, [
				e,
				i,
				o
			]), mt();
			return;
		}
	}
	ur(e, n, i, r, o);
}
function ur(e, t, n, r = !0, i = !1) {
	if (i) throw e;
	console.error(e);
}
var dr = [], fr = -1, pr = [], mr = null, hr = 0, gr = /* @__PURE__ */ Promise.resolve(), _r = null;
function vr(e) {
	let t = _r || gr;
	return e ? t.then(this ? e.bind(this) : e) : t;
}
function yr(e) {
	let t = fr + 1, n = dr.length;
	for (; t < n;) {
		let r = t + n >>> 1, i = dr[r], a = Tr(i);
		a < e || a === e && i.flags & 2 ? t = r + 1 : n = r;
	}
	return t;
}
function br(e) {
	if (!(e.flags & 1)) {
		let t = Tr(e), n = dr[dr.length - 1];
		!n || !(e.flags & 2) && t >= Tr(n) ? dr.push(e) : dr.splice(yr(t), 0, e), e.flags |= 1, xr();
	}
}
function xr() {
	_r || (_r = gr.then(Er));
}
function Sr(e) {
	if (!S(e)) mr && e.id === -1 ? mr.splice(hr + 1, 0, e) : e.flags & 1 || (pr.push(e), e.flags |= 1);
	else for (let t = 0; t < e.length; t++) pr.push(e[t]);
	xr();
}
function Cr(e, t, n = fr + 1) {
	for (; n < dr.length; n++) {
		let t = dr[n];
		if (t && t.flags & 2) {
			if (e && t.id !== e.uid) continue;
			dr.splice(n, 1), n--, t.flags & 4 && (t.flags &= -2), t(), t.flags & 4 || (t.flags &= -2);
		}
	}
}
function wr(e) {
	if (pr.length) {
		let e = [...new Set(pr)].sort((e, t) => Tr(e) - Tr(t));
		if (pr.length = 0, mr) {
			for (let t = 0; t < e.length; t++) mr.push(e[t]);
			return;
		}
		for (mr = e, hr = 0; hr < mr.length; hr++) {
			let e = mr[hr];
			e.flags & 4 && (e.flags &= -2), e.flags & 8 || e(), e.flags &= -2;
		}
		mr = null, hr = 0;
	}
}
var Tr = (e) => e.id == null ? e.flags & 2 ? -1 : Infinity : e.id;
function Er(e) {
	try {
		for (fr = 0; fr < dr.length; fr++) {
			let e = dr[fr];
			e && !(e.flags & 8) && (e.flags & 4 && (e.flags &= -2), sr(e, e.i, e.i ? 15 : 14), e.flags & 4 || (e.flags &= -2));
		}
	} finally {
		for (; fr < dr.length; fr++) {
			let e = dr[fr];
			e && (e.flags &= -2);
		}
		fr = -1, dr.length = 0, wr(e), _r = null, (dr.length || pr.length) && Er(e);
	}
}
var Dr, Or = [], kr = !1;
function Ar(e, ...t) {
	Dr ? Dr.emit(e, ...t) : kr || Or.push({
		event: e,
		args: t
	});
}
function jr(e, t) {
	Dr = e, Dr ? (Dr.enabled = !0, Or.forEach(({ event: e, args: t }) => Dr.emit(e, ...t)), Or = []) : typeof window < "u" && window.HTMLElement && !(window.navigator?.userAgent)?.includes("jsdom") ? ((t.__VUE_DEVTOOLS_HOOK_REPLAY__ = t.__VUE_DEVTOOLS_HOOK_REPLAY__ || []).push((e) => {
		jr(e, t);
	}), setTimeout(() => {
		Dr || (t.__VUE_DEVTOOLS_HOOK_REPLAY__ = null, kr = !0, Or = []);
	}, 3e3)) : (kr = !0, Or = []);
}
function Mr(e, t) {
	Ar("app:init", e, t, {
		Fragment: H,
		Text: Ks,
		Comment: U,
		Static: qs
	});
}
function Nr(e) {
	Ar("app:unmount", e);
}
var Pr = /* @__PURE__ */ Rr("component:added"), Fr = /* @__PURE__ */ Rr("component:updated"), Ir = /* @__PURE__ */ Rr("component:removed"), Lr = (e) => {
	Dr && typeof Dr.cleanupBuffer == "function" && !Dr.cleanupBuffer(e) && Ir(e);
};
// @__NO_SIDE_EFFECTS__
function Rr(e) {
	return (t) => {
		Ar(e, t.appContext.app, t.uid, t.parent ? t.parent.uid : void 0, t);
	};
}
function zr(e, t, n) {
	Ar("component:emit", e.appContext.app, e, t, n);
}
var B = null, Br = null;
function Vr(e) {
	let t = B;
	return B = e, Br = e && e.type.__scopeId || null, t;
}
function Hr(e) {
	Br = e;
}
function Ur() {
	Br = null;
}
var Wr = (e) => Gr;
function Gr(e, t = B, n) {
	if (!t || e._n) return e;
	let r = (...n) => {
		r._d && $s(-1);
		let i = Vr(t), a = Js.length, o;
		try {
			o = e(...n);
		} finally {
			for (let e = Js.length; e > a; e--) Zs();
			Vr(i), r._d && $s(1);
		}
		return __VUE_PROD_DEVTOOLS__ && Fr(t), o;
	};
	return r._n = !0, r._c = !0, r._d = !0, r;
}
function Kr(e, t) {
	if (B === null) return e;
	let n = Vc(B), r = e.dirs || (e.dirs = []);
	for (let e = 0; e < t.length; e++) {
		let [i, a, o, s = f] = t[e];
		i && (D(i) && (i = {
			mounted: i,
			updated: i
		}), i.deep && qn(a), r.push({
			dir: i,
			instance: n,
			value: a,
			oldValue: void 0,
			arg: o,
			modifiers: s
		}));
	}
	return e;
}
function qr(e, t, n, r) {
	let i = e.dirs, a = t && t.dirs;
	for (let o = 0; o < i.length; o++) {
		let s = i[o];
		a && (s.oldValue = a[o].value);
		let c = s.dir[r];
		c && (pt(), cr(c, n, 8, [
			e.el,
			s,
			e,
			t
		]), mt());
	}
}
function Jr(e, t) {
	if (Cc) {
		let n = Cc.provides, r = Cc.parent && Cc.parent.provides;
		r === n && (n = Cc.provides = Object.create(r)), n[e] = t;
	}
}
function Yr(e, t, n = !1) {
	let r = wc();
	if (r || Ho) {
		let i = Ho ? Ho._context.provides : r ? r.parent == null || r.ce ? r.vnode.appContext && r.vnode.appContext.provides : r.parent.provides : void 0;
		if (i && e in i) return i[e];
		if (arguments.length > 1) return n && D(t) ? t.call(r && r.proxy) : t;
	}
}
function Xr() {
	return !!(wc() || Ho);
}
var Zr = /* @__PURE__ */ Symbol.for("v-scx"), Qr = () => Yr(Zr);
function $r(e, t) {
	return ri(e, null, t);
}
function ei(e, t) {
	return ri(e, null, { flush: "post" });
}
function ti(e, t) {
	return ri(e, null, { flush: "sync" });
}
function ni(e, t, n) {
	return ri(e, t, n);
}
function ri(e, t, n = f) {
	let { immediate: r, deep: i, flush: a, once: o } = n, s = v({}, n), c = t && r || !t && a !== "post", l;
	if (Ac) {
		if (a === "sync") {
			let e = Qr();
			l = e.__watcherHandles || (e.__watcherHandles = []);
		} else if (!c) {
			let e = () => {};
			return e.stop = m, e.resume = m, e.pause = m, e;
		}
	}
	let u = Cc;
	s.call = (e, t, n) => cr(e, u, t, n);
	let d = !1;
	a === "post" ? s.scheduler = (e) => {
		V(e, u && u.suspense);
	} : a !== "sync" && (d = !0, s.scheduler = (e, t) => {
		t ? e() : br(e);
	}), s.augmentJob = (e) => {
		t && (e.flags |= 4), d && (e.flags |= 2, u && (e.id = u.uid, e.i = u));
	};
	let p = Kn(e, t, s);
	return Ac && (l ? l.push(p) : c && p()), p;
}
function ii(e, t, n) {
	let r = this.proxy, i = O(e) ? e.includes(".") ? ai(r, e) : () => r[e] : e.bind(r, r), a;
	D(t) ? a = t : (a = t.handler, n = t);
	let o = Dc(this), s = ri(i, a.bind(r), n);
	return o(), s;
}
function ai(e, t) {
	let n = t.split(".");
	return () => {
		let t = e;
		for (let e = 0; e < n.length && t; e++) t = t[n[e]];
		return t;
	};
}
var oi = /* @__PURE__ */ new WeakMap(), si = /* @__PURE__ */ Symbol("_vte"), ci = (e) => e.__isTeleport, li = (e) => e && (e.disabled || e.disabled === ""), ui = (e) => e && (e.defer || e.defer === ""), di = (e) => typeof SVGElement < "u" && e instanceof SVGElement, fi = (e) => typeof MathMLElement == "function" && e instanceof MathMLElement, pi = (e, t) => {
	let n = e && e.to;
	return O(n) ? t ? t(n) : null : n;
}, mi = {
	name: "Teleport",
	__isTeleport: !0,
	process(e, t, n, r, i, a, o, s, c, l) {
		let { mc: u, pc: d, pbc: f, o: { insert: p, querySelector: m, createText: h, createComment: g, parentNode: _ } } = l, v = li(t.props), { dynamicChildren: y } = t, b = (e, t, n) => {
			e.shapeFlag & 16 && u(e.children, t, n, i, a, o, s, c);
		}, x = (e = t) => {
			let n = li(e.props), r = e.target = pi(e.props, m), a = yi(r, e, h, p);
			r && (o !== "svg" && di(r) ? o = "svg" : o !== "mathml" && fi(r) && (o = "mathml"), i && i.isCE && (i.ce._teleportTargets || (i.ce._teleportTargets = /* @__PURE__ */ new Set())).add(r), n || (b(e, r, a), vi(e, !1)));
		}, S = (e) => {
			let t = () => {
				if (oi.get(e) === t) {
					if (oi.delete(e), li(e.props)) {
						let t = _(e.el) || n;
						b(e, t, e.anchor), vi(e, !0);
					}
					x(e);
				}
			};
			oi.set(e, t), V(t, a);
		};
		if (e == null) {
			let e = t.el = h(""), i = t.anchor = h("");
			if (p(e, n, r), p(i, n, r), ui(t.props) || a && a.pendingBranch) {
				S(t);
				return;
			}
			v && (b(t, n, i), vi(t, !0)), x();
		} else {
			t.el = e.el;
			let r = t.anchor = e.anchor, u = oi.get(e);
			if (u) {
				u.flags |= 8, oi.delete(e), S(t);
				return;
			}
			t.targetStart = e.targetStart;
			let p = t.target = e.target, h = t.targetAnchor = e.targetAnchor, g = li(e.props), _ = g ? n : p, b = g ? r : h;
			if (o === "svg" || di(p) ? o = "svg" : (o === "mathml" || fi(p)) && (o = "mathml"), y ? (f(e.dynamicChildren, y, _, i, a, o, s), Os(e, t, !0)) : c || d(e, t, _, b, i, a, o, s, !1), v) g ? t.props && e.props && t.props.to !== e.props.to && (t.props.to = e.props.to) : hi(t, n, r, l, 1);
			else if ((t.props && t.props.to) !== (e.props && e.props.to)) {
				let e = pi(t.props, m);
				e && (t.target = e, hi(t, e, null, l, 0));
			} else g && hi(t, p, h, l, 1);
			vi(t, v);
		}
	},
	remove(e, t, n, { um: r, o: { remove: i } }, a) {
		let { shapeFlag: o, children: s, anchor: c, targetStart: l, targetAnchor: u, target: d, props: f } = e, p = li(f), m = a || !p, h = oi.get(e);
		if (h && (h.flags |= 8, oi.delete(e)), d && (i(l), i(u)), a && i(c), !h && (p || d) && o & 16) for (let e = 0; e < s.length; e++) {
			let i = s[e];
			r(i, t, n, m, !!i.dynamicChildren);
		}
	},
	move: hi,
	hydrate: gi
};
function hi(e, t, n, { o: { insert: r }, m: i }, a = 2) {
	a === 0 && r(e.targetAnchor, t, n);
	let { el: o, anchor: s, shapeFlag: c, children: l, props: u } = e, d = a === 2;
	if (d && r(o, t, n), !oi.has(e) && (!d || li(u)) && c & 16) for (let e = 0; e < l.length; e++) i(l[e], t, n, 2);
	d && r(s, t, n);
}
function gi(e, t, n, r, i, a, { o: { nextSibling: o, parentNode: s, querySelector: c, insert: l, createText: u } }, d) {
	function f(e, n) {
		let r = n;
		for (; r;) {
			if (r && r.nodeType === 8) {
				if (r.data === "teleport start anchor") t.targetStart = r;
				else if (r.data === "teleport anchor") {
					t.targetAnchor = r, e._lpa = t.targetAnchor && o(t.targetAnchor);
					break;
				}
			}
			r = o(r);
		}
	}
	function p(e, t) {
		t.anchor = d(o(e), t, s(e), n, r, i, a);
	}
	let m = t.target = pi(t.props, c), h = li(t.props);
	if (m) {
		let c = m._lpa || m.firstChild;
		t.shapeFlag & 16 && (h ? (p(e, t), f(m, c), t.targetAnchor || yi(m, t, u, l, s(e) === m ? e : null)) : (t.anchor = o(e), f(m, c), t.targetAnchor || yi(m, t, u, l), d(c && o(c), t, m, n, r, i, a))), vi(t, h);
	} else h && t.shapeFlag & 16 && (p(e, t), t.targetStart = e, t.targetAnchor = o(e));
	return t.anchor && o(t.anchor);
}
var _i = mi;
function vi(e, t) {
	let n = e.ctx;
	if (n && n.ut) {
		let r, i;
		for (t ? (r = e.el, i = e.anchor) : (r = e.targetStart, i = e.targetAnchor); r && r !== i;) r.nodeType === 1 && r.setAttribute("data-v-owner", n.uid), r = r.nextSibling;
		n.ut();
	}
}
function yi(e, t, n, r, i = null) {
	let a = t.targetStart = n(""), o = t.targetAnchor = n("");
	return a[si] = o, e && (r(a, e, i), r(o, e, i)), o;
}
var bi = /* @__PURE__ */ Symbol("_leaveCb"), xi = /* @__PURE__ */ Symbol("_enterCb");
function Si() {
	let e = {
		isMounted: !1,
		isLeaving: !1,
		isUnmounting: !1,
		leavingVNodes: /* @__PURE__ */ new Map()
	};
	return Fa(() => {
		e.isMounted = !0;
	}), Ra(() => {
		e.isUnmounting = !0;
	}), e;
}
var Ci = [Function, Array], wi = {
	mode: String,
	appear: Boolean,
	persisted: Boolean,
	onBeforeEnter: Ci,
	onEnter: Ci,
	onAfterEnter: Ci,
	onEnterCancelled: Ci,
	onBeforeLeave: Ci,
	onLeave: Ci,
	onAfterLeave: Ci,
	onLeaveCancelled: Ci,
	onBeforeAppear: Ci,
	onAppear: Ci,
	onAfterAppear: Ci,
	onAppearCancelled: Ci
}, Ti = (e) => {
	let t = e.subTree;
	return t.component ? Ti(t.component) : t;
}, Ei = {
	name: "BaseTransition",
	props: wi,
	setup(e, { slots: t }) {
		let n = wc(), r = Si();
		return () => {
			let i = t.default && Pi(t.default(), !0), a = i && i.length ? Di(i) : n.subTree ? mc() : void 0;
			if (!a) return;
			let o = /* @__PURE__ */ R(e), { mode: s } = o;
			if (r.isLeaving) return ji(a);
			let c = Mi(a);
			if (!c) return ji(a);
			let l = Ai(c, o, r, n, (e) => l = e);
			c.type !== U && Ni(c, l);
			let u = n.subTree && Mi(n.subTree);
			if (u && u.type !== U && !ic(u, c) && Ti(n).type !== U) {
				let e = Ai(u, o, r, n);
				if (Ni(u, e), s === "out-in" && c.type !== U) return r.isLeaving = !0, e.afterLeave = () => {
					r.isLeaving = !1, n.job.flags & 8 || n.update(), delete e.afterLeave, u = void 0;
				}, ji(a);
				s === "in-out" && c.type !== U ? e.delayLeave = (e, t, n) => {
					let i = ki(r, u);
					i[String(u.key)] = u, e[bi] = () => {
						t(), e[bi] = void 0, delete l.delayedLeave, u = void 0;
					}, l.delayedLeave = () => {
						n(), delete l.delayedLeave, u = void 0;
					};
				} : u = void 0;
			} else u && (u = void 0);
			return a;
		};
	}
};
function Di(e) {
	let t = e[0];
	if (e.length > 1) {
		for (let n of e) if (n.type !== U) {
			t = n;
			break;
		}
	}
	return t;
}
var Oi = Ei;
function ki(e, t) {
	let { leavingVNodes: n } = e, r = n.get(t.type);
	return r || (r = /* @__PURE__ */ Object.create(null), n.set(t.type, r)), r;
}
function Ai(e, t, n, r, i) {
	let { appear: a, mode: o, persisted: s = !1, onBeforeEnter: c, onEnter: l, onAfterEnter: u, onEnterCancelled: d, onBeforeLeave: f, onLeave: p, onAfterLeave: m, onLeaveCancelled: h, onBeforeAppear: g, onAppear: _, onAfterAppear: v, onAppearCancelled: y } = t, b = String(e.key), x = ki(n, e), C = (e, t) => {
		e && cr(e, r, 9, t);
	}, w = (e, t) => {
		let n = t[1];
		C(e, t), S(e) ? e.every((e) => e.length <= 1) && n() : e.length <= 1 && n();
	}, T = {
		mode: o,
		persisted: s,
		beforeEnter(t) {
			let r = c;
			if (!n.isMounted) {
				if (a) r = g || c;
				else return;
			}
			t[bi] && t[bi](!0);
			let i = x[b];
			i && ic(e, i) && i.el[bi] && i.el[bi](), C(r, [t]);
		},
		enter(t) {
			if (x[b] === e) return;
			let r = l, i = u, o = d;
			if (!n.isMounted) {
				if (a) r = _ || l, i = v || u, o = y || d;
				else return;
			}
			let s = !1;
			t[xi] = (e) => {
				s || (s = !0, C(e ? o : i, [t]), T.delayedLeave && T.delayedLeave(), t[xi] = void 0);
			};
			let c = t[xi].bind(null, !1);
			r ? w(r, [t, c]) : c();
		},
		leave(t, r) {
			let i = String(e.key);
			if (t[xi] && t[xi](!0), n.isUnmounting) return r();
			C(f, [t]);
			let a = !1;
			t[bi] = (n) => {
				a || (a = !0, r(), C(n ? h : m, [t]), t[bi] = void 0, x[i] === e && delete x[i]);
			};
			let o = t[bi].bind(null, !1);
			x[i] = e, p ? w(p, [t, o]) : o();
		},
		clone(e) {
			let a = Ai(e, t, n, r, i);
			return i && i(a), a;
		}
	};
	return T;
}
function ji(e) {
	if (Ca(e)) return e = dc(e), e.children = null, e;
}
function Mi(e) {
	if (!Ca(e)) return ci(e.type) && e.children ? Di(e.children) : e;
	if (e.component) return e.component.subTree;
	let { shapeFlag: t, children: n } = e;
	if (n) {
		if (t & 16) return n[0];
		if (t & 32 && D(n.default)) return n.default();
	}
}
function Ni(e, t) {
	if (e.shapeFlag & 6 && e.component) {
		e.transition = t;
		let n = e.component.subTree;
		Ni(ci(n.type) && Mi(n) || n, t);
	} else e.shapeFlag & 128 ? (e.ssContent.transition = t.clone(e.ssContent), e.ssFallback.transition = t.clone(e.ssFallback)) : e.transition = t;
}
function Pi(e, t = !1, n) {
	let r = [], i = 0;
	for (let a = 0; a < e.length; a++) {
		let o = e[a], s = n == null ? o.key : String(n) + String(o.key == null ? a : o.key);
		o.type === H ? (o.patchFlag & 128 && i++, r = r.concat(Pi(o.children, t, s))) : (t || o.type !== U) && r.push(s == null ? o : dc(o, { key: s }));
	}
	if (i > 1) for (let e = 0; e < r.length; e++) r[e].patchFlag = -2;
	return r;
}
// @__NO_SIDE_EFFECTS__
function Fi(e, t) {
	return D(e) ? /* @__PURE__ */ v({ name: e.name }, t, { setup: e }) : e;
}
function Ii() {
	let e = wc();
	return e ? (e.appContext.config.idPrefix || "v") + "-" + e.ids[0] + e.ids[1]++ : "";
}
function Li(e) {
	e.ids = [
		e.ids[0] + e.ids[2]++ + "-",
		0,
		0
	];
}
function Ri(e) {
	let t = wc(), n = /* @__PURE__ */ Sn(null);
	if (t) {
		let r = t.refs === f ? t.refs = {} : t.refs;
		Object.defineProperty(r, e, {
			enumerable: !0,
			get: () => n.value,
			set: (e) => n.value = e
		});
	}
	return n;
}
function zi(e, t) {
	let n;
	return !!((n = Object.getOwnPropertyDescriptor(e, t)) && !n.configurable);
}
var Bi = /* @__PURE__ */ new WeakMap();
function Vi(e, t, n, r, i = !1) {
	if (S(e)) {
		e.forEach((e, a) => Vi(e, t && (S(t) ? t[a] : t), n, r, i));
		return;
	}
	if (ba(r) && !i) {
		r.shapeFlag & 512 && r.type.__asyncResolved && r.component.subTree.component && Vi(e, t, n, r.component.subTree);
		return;
	}
	let a = r.shapeFlag & 4 ? Vc(r.component) : r.el, o = i ? null : a, { i: s, r: c } = e, l = t && t.r, u = s.refs === f ? s.refs = {} : s.refs, d = s.setupState, p = /* @__PURE__ */ R(d), m = d === f ? h : (e) => !zi(u, e) && x(p, e), g = (e, t) => !(t && zi(u, t));
	if (l != null && l !== c) {
		if (Hi(t), O(l)) u[l] = null, m(l) && (d[l] = null);
		else if (/* @__PURE__ */ z(l)) {
			let e = t;
			g(l, e.k) && (l.value = null), e.k && (u[e.k] = null);
		}
	}
	if (D(c)) sr(c, s, 12, [o, u]);
	else {
		let t = O(c), r = /* @__PURE__ */ z(c);
		if (t || r) {
			let s = () => {
				if (e.f) {
					let n = t ? m(c) ? d[c] : u[c] : g(c) || !e.k ? c.value : u[e.k];
					if (i) S(n) && y(n, a);
					else if (S(n)) n.includes(a) || n.push(a);
					else if (t) u[c] = [a], m(c) && (d[c] = u[c]);
					else {
						let t = [a];
						g(c, e.k) && (c.value = t), e.k && (u[e.k] = t);
					}
				} else t ? (u[c] = o, m(c) && (d[c] = o)) : r && (g(c, e.k) && (c.value = o), e.k && (u[e.k] = o));
			};
			if (o) {
				let t = () => {
					s(), Bi.delete(e);
				};
				t.id = -1, Bi.set(e, t), V(t, n);
			} else Hi(e), s();
		}
	}
}
function Hi(e) {
	let t = Bi.get(e);
	t && (t.flags |= 8, Bi.delete(e));
}
var Ui = !1, Wi = () => {
	Ui || (console.error("Hydration completed but contains mismatches."), Ui = !0);
}, Gi = (e) => e.namespaceURI.includes("svg") && e.tagName !== "foreignObject", Ki = (e) => e.namespaceURI.includes("MathML"), qi = (e) => {
	if (e.nodeType === 1) {
		if (Gi(e)) return "svg";
		if (Ki(e)) return "mathml";
	}
}, Ji = (e) => e.nodeType === 8;
function Yi(e) {
	let { mt: t, p: n, o: { patchProp: r, createText: i, nextSibling: a, parentNode: o, remove: s, insert: c, createComment: l } } = e, u = (e, t) => {
		t.hasChildNodes() ? (d(t.firstChild, e, null, null, null), wr(), t._vnode = e) : (__VUE_PROD_HYDRATION_MISMATCH_DETAILS__ && Qn("Attempting to hydrate existing markup but container is empty. Performing full mount instead."), n(null, e, t), wr(), t._vnode = e);
	}, d = (n, r, s, l, u, g = !1) => {
		g = g || !!r.dynamicChildren;
		let b = Ji(n) && n.data === "[", x = () => h(n, r, s, l, u, b), { type: S, ref: C, shapeFlag: w, patchFlag: T } = r, E = n.nodeType;
		r.el = n, __VUE_PROD_DEVTOOLS__ && (fe(n, "__vnode", r, !0), fe(n, "__vueParentComponent", s, !0)), T === -2 && (g = !1, r.dynamicChildren = null);
		let D = null;
		switch (S) {
			case Ks:
				E === 3 ? (n.data !== r.children && (__VUE_PROD_HYDRATION_MISMATCH_DETAILS__ && Qn("Hydration text mismatch in", n.parentNode, `
  - rendered on server: ${JSON.stringify(n.data)}
  - expected on client: ${JSON.stringify(r.children)}`), Wi(), n.data = r.children), D = a(n)) : r.children === "" ? (c(r.el = i(""), o(n), n), D = n) : D = x();
				break;
			case U:
				y(n) ? (D = a(n), v(r.el = n.content.firstChild, n, s)) : D = E !== 8 || b ? x() : a(n);
				break;
			case qs:
				if (b && (n = a(n), E = n.nodeType), E === 1 || E === 3) {
					D = n;
					let e = !r.children.length;
					for (let t = 0; t < r.staticCount; t++) e && (r.children += D.nodeType === 1 ? D.outerHTML : D.data), t === r.staticCount - 1 && (r.anchor = D), D = a(D);
					return b ? a(D) : D;
				}
				x();
				break;
			case H:
				D = b ? m(n, r, s, l, u, g) : x();
				break;
			default: if (w & 1) D = (E !== 1 || r.type.toLowerCase() !== n.tagName.toLowerCase()) && !y(n) ? x() : f(n, r, s, l, u, g);
			else if (w & 6) {
				r.slotScopeIds = u;
				let e = o(n);
				if (D = b ? _(n) : Ji(n) && n.data === "teleport start" ? _(n, n.data, "teleport end") : a(n), t(r, e, null, s, l, qi(e), g), (ba(r) || r.component.asyncDep) && !r.component.subTree) {
					let t;
					b ? (t = W(qs), t.anchor = D ? D.previousSibling : e.lastChild) : t = n.nodeType === 3 ? fc("") : W(n.nodeType === 8 ? U : "div"), t.el = n, r.component.subTree = t;
				}
			} else w & 64 ? D = E === 8 ? r.type.hydrate(n, r, s, l, u, g, e, p) : x() : w & 128 ? D = r.type.hydrate(n, r, s, l, qi(o(n)), u, g, e, d) : __VUE_PROD_HYDRATION_MISMATCH_DETAILS__ && Qn("Invalid HostVNode type:", S, `(${typeof S})`);
		}
		return C != null && Vi(C, null, l, r), D;
	}, f = (e, t, n, i, a, o) => {
		o = o || !!t.dynamicChildren;
		let { type: c, dynamicProps: l, props: u, patchFlag: d, shapeFlag: f, dirs: m, transition: h } = t, _ = c === "input" || c === "option", b = !!l;
		if (_ || b || d !== -1) {
			m && qr(t, null, n, "created");
			let c = !1;
			if (y(e)) {
				c = Ds(null, h) && n && n.vnode.props && n.vnode.props.appear;
				let r = e.content.firstChild;
				if (c) {
					let e = r.getAttribute("class");
					e && (r.$cls = e), h.beforeEnter(r);
				}
				v(r, e, n), t.el = e = r;
			}
			if (f & 16 && !(u && (u.innerHTML || u.textContent))) {
				let r = p(e.firstChild, t, e, n, i, a, o);
				for (r && !sa(e, 1) && (__VUE_PROD_HYDRATION_MISMATCH_DETAILS__ && Qn("Hydration children mismatch on", e, "\nServer rendered element contains more child nodes than client vdom."), Wi()); r;) {
					let e = r;
					r = r.nextSibling, s(e);
				}
			} else if (f & 8) {
				let n = t.children;
				n[0] === "\n" && (e.tagName === "PRE" || e.tagName === "TEXTAREA") && (n = n.slice(1));
				let { textContent: r } = e;
				r !== n && r !== n.replace(/\r\n|\r/g, "\n") && (sa(e, 0) || (__VUE_PROD_HYDRATION_MISMATCH_DETAILS__ && Qn("Hydration text content mismatch on", e, `
  - rendered on server: ${r}
  - expected on client: ${n}`), Wi()), e.textContent = t.children);
			}
			if (u) {
				if (__VUE_PROD_HYDRATION_MISMATCH_DETAILS__ || _ || b || !o || d & 48) {
					let i = e.tagName.includes("-"), a = e.namespaceURI.includes("svg") ? "svg" : e.namespaceURI.includes("MathML") ? "mathml" : void 0;
					for (let o in u) if (__VUE_PROD_HYDRATION_MISMATCH_DETAILS__ && !(m && m.some((e) => e.dir.created)) && Qi(e, o, u[o], t, n) && Wi(), _ && (o.endsWith("value") || o === "indeterminate") || g(o) && !ae(o) || o[0] === "." || i && !ae(o) || l && l.includes(o)) {
						if (Zi(e, o, u[o])) continue;
						r(e, o, null, u[o], a, n);
					}
				} else if (u.onClick) r(e, "onClick", null, u.onClick, void 0, n);
				else if (d & 4 && /* @__PURE__ */ mn(u.style)) for (let e in u.style) u.style[e];
			}
			let x;
			(x = u && u.onVnodeBeforeMount) && yc(x, n, t), m && qr(t, null, n, "beforeMount"), ((x = u && u.onVnodeMounted) || m || c) && Us(() => {
				x && yc(x, n, t), c && h.enter(e), m && qr(t, null, n, "mounted");
			}, i);
		}
		return e.nextSibling;
	}, p = (e, t, r, o, s, l, u) => {
		u = u || !!t.dynamicChildren;
		let f = t.children, p = f.length, m = !1;
		for (let t = 0; t < p; t++) {
			let h = u ? f[t] : f[t] = hc(f[t]), g = h.type === Ks;
			e ? (g && !u && t + 1 < p && hc(f[t + 1]).type === Ks && (c(i(e.data.slice(h.children.length)), r, a(e)), e.data = h.children), e = d(e, h, o, s, l, u)) : g && !h.children ? c(h.el = i(""), r) : (m || (m = !0, sa(r, 1) || (__VUE_PROD_HYDRATION_MISMATCH_DETAILS__ && Qn("Hydration children mismatch on", r, "\nServer rendered element contains fewer child nodes than client vdom."), Wi())), n(null, h, r, null, o, s, qi(r), l));
		}
		return e;
	}, m = (e, t, n, r, i, s) => {
		let { slotScopeIds: u } = t;
		u && (i = i ? i.concat(u) : u);
		let d = o(e), f = p(a(e), t, d, n, r, i, s);
		return f && Ji(f) && f.data === "]" ? a(t.anchor = f) : (Wi(), c(t.anchor = l("]"), d, f), f);
	}, h = (e, t, r, i, c, l) => {
		if (la(e, t) || (__VUE_PROD_HYDRATION_MISMATCH_DETAILS__ && Qn("Hydration node mismatch:\n- rendered on server:", e, e.nodeType === 3 ? "(text)" : Ji(e) && e.data === "[" ? "(start of fragment)" : "", "\n- expected on client:", t.type), Wi()), t.el = null, l) {
			let t = _(e);
			for (;;) {
				let n = a(e);
				if (n && n !== t) s(n);
				else break;
			}
		}
		let u = a(e), d = o(e);
		return s(e), n(null, t, d, u, r, i, qi(d), c), r && (r.vnode.el = t.el, ns(r, t.el)), u;
	}, _ = (e, t = "[", n = "]") => {
		let r = 0;
		for (; e;) if (e = a(e), e && Ji(e) && (e.data === t && r++, e.data === n)) {
			if (r === 0) return a(e);
			r--;
		}
		return e;
	}, v = (e, t, n) => {
		let r = t.parentNode;
		r && r.replaceChild(e, t);
		let i = n;
		for (; i;) i.vnode.el === t && (i.vnode.el = i.subTree.el = e), i = i.parent;
	}, y = (e) => e.nodeType === 1 && e.tagName === "TEMPLATE";
	return [u, d];
}
var Xi = /* @__PURE__ */ new Set([
	"src",
	"srcset",
	"href",
	"poster"
]);
function Zi(e, t, n) {
	return Xi.has(t) ? e.getAttribute(t) === (n == null ? null : `${n}`) : !1;
}
function Qi(e, t, n, r, i) {
	let a, o, s, c;
	if (t === "class") e.$cls ? (s = e.$cls, delete e.$cls) : s = e.getAttribute("class"), c = Ce(n), ta(ea(s || ""), ea(c)) || (a = 2, o = "class");
	else if (t === "style") {
		s = e.getAttribute("style") || "", c = O(n) ? n : Se(ve(n));
		let t = na(s), l = na(c);
		if (r.dirs) for (let { dir: e, value: t } of r.dirs) e.name === "show" && !t && l.set("display", "none");
		i && ia(i, r, l), ra(t, l) || (a = 3, o = "style");
	} else (e instanceof SVGElement && Ae(t) || e instanceof HTMLElement && (De(t) || ke(t))) && (t === "hidden" ? (s = $i(e.getAttribute(t)), c = $i(n)) : De(t) ? (s = e.hasAttribute(t), c = Oe(n)) : n == null ? (s = e.hasAttribute(t), c = !1) : (s = e.hasAttribute(t) ? e.getAttribute(t) : t === "value" && e.tagName === "TEXTAREA" && e.value, c = je(n) ? String(n) : !1), s !== c && (a = 4, o = t));
	if (a != null && !sa(e, a)) {
		let t = (e) => e === !1 ? "(not rendered)" : `${o}="${e}"`;
		return Qn(`Hydration ${oa[a]} mismatch on`, e, `
  - rendered on server: ${t(s)}
  - expected on client: ${t(c)}
  Note: this mismatch is check-only. The DOM will not be rectified in production due to performance overhead.
  You should fix the source of the mismatch.`), !0;
	}
	return !1;
}
function $i(e) {
	return je(e) ? O(e) ? e.toLowerCase() === "until-found" ? "until-found" : "" : Oe(e) ? "" : !1 : !1;
}
function ea(e) {
	return new Set(e.trim().split(/\s+/));
}
function ta(e, t) {
	if (e.size !== t.size) return !1;
	for (let n of e) if (!t.has(n)) return !1;
	return !0;
}
function na(e) {
	let t = /* @__PURE__ */ new Map();
	for (let n of e.split(";")) {
		let [e, r] = n.split(":");
		e = e.trim(), r = r && r.trim(), e && r && t.set(e, r);
	}
	return t;
}
function ra(e, t) {
	if (e.size !== t.size) return !1;
	for (let [n, r] of e) if (r !== t.get(n)) return !1;
	return !0;
}
function ia(e, t, n) {
	let r = e.subTree;
	if (e.getCssVars && (t === r || r && r.type === H && r.children.includes(t))) {
		let t = e.getCssVars();
		for (let e in t) {
			let r = We(t[e]);
			n.set(`--${Ne(e, !1)}`, r);
		}
	}
	t === r && e.parent && ia(e.parent, e.vnode, n);
}
var aa = "data-allow-mismatch", oa = {
	0: "text",
	1: "children",
	2: "class",
	3: "style",
	4: "attribute"
};
function sa(e, t) {
	if (t === 0 || t === 1) for (; e && !e.hasAttribute(aa);) e = e.parentElement;
	return ca(e && e.getAttribute(aa), t);
}
function ca(e, t) {
	if (e == null) return !1;
	if (e === "") return !0;
	{
		let n = e.split(",");
		return t === 0 && n.includes("children") ? !0 : n.includes(oa[t]);
	}
}
function la(e, t) {
	return sa(e.parentElement, 1) || ua(e) || da(t);
}
function ua(e) {
	return e.nodeType === 1 && ca(e.getAttribute(aa), 1);
}
function da({ props: e }) {
	let t = e && e[aa];
	return typeof t == "string" && ca(t, 1);
}
var fa = ge().requestIdleCallback || ((e) => setTimeout(e, 1)), pa = ge().cancelIdleCallback || ((e) => clearTimeout(e)), ma = (e = 1e4) => (t) => {
	let n = fa(t, { timeout: e });
	return () => pa(n);
};
function ha(e) {
	let { top: t, left: n, bottom: r, right: i } = e.getBoundingClientRect(), { innerHeight: a, innerWidth: o } = window;
	return (t > 0 && t < a || r > 0 && r < a) && (n > 0 && n < o || i > 0 && i < o);
}
var ga = (e) => (t, n) => {
	let r = new IntersectionObserver((e) => {
		for (let n of e) if (n.isIntersecting) {
			r.disconnect(), t();
			break;
		}
	}, e);
	return n((e) => {
		if (e instanceof Element) {
			if (ha(e)) return t(), r.disconnect(), !1;
			r.observe(e);
		}
	}), () => r.disconnect();
}, _a = (e) => (t) => {
	if (e) {
		let n = matchMedia(e);
		if (n.matches) t();
		else return n.addEventListener("change", t, { once: !0 }), () => n.removeEventListener("change", t);
	}
}, va = (e = []) => (t, n) => {
	O(e) && (e = [e]);
	let r = !1, i = (e) => {
		r || (r = !0, a(), t(), e.target.dispatchEvent(new e.constructor(e.type, e)));
	}, a = () => {
		n((t) => {
			for (let n of e) t.removeEventListener(n, i);
		});
	};
	return n((t) => {
		for (let n of e) t.addEventListener(n, i, { once: !0 });
	}), a;
};
function ya(e, t) {
	if (Ji(e) && e.data === "[") {
		let n = 1, r = e.nextSibling;
		for (; r;) {
			if (r.nodeType === 1) {
				if (t(r) === !1) break;
			} else if (Ji(r)) {
				if (r.data === "]") {
					if (--n === 0) break;
				} else r.data === "[" && n++;
			}
			r = r.nextSibling;
		}
	} else t(e);
}
var ba = (e) => !!e.type.__asyncLoader;
// @__NO_SIDE_EFFECTS__
function xa(e) {
	D(e) && (e = { loader: e });
	let { loader: t, loadingComponent: n, errorComponent: r, delay: i = 200, hydrate: a, timeout: o, suspensible: s = !0, onError: c } = e, l = null, u, d = 0, f = () => (d++, l = null, p()), p = () => {
		let e;
		return l || (e = l = t().catch((e) => {
			if (e = e instanceof Error ? e : Error(String(e)), c) return new Promise((t, n) => {
				c(e, () => t(f()), () => n(e), d + 1);
			});
			throw e;
		}).then((t) => e !== l && l ? l : (t && (t.__esModule || t[Symbol.toStringTag] === "Module") && (t = t.default), u = t, t)));
	};
	return /* @__PURE__ */ Fi({
		name: "AsyncComponentWrapper",
		__asyncLoader: p,
		__asyncHydrate(e, t, n) {
			let r = e.isConnected, i = !1;
			(t.bu || (t.bu = [])).push(() => i = !0);
			let o = () => {
				i || !e.parentNode || r && !e.isConnected || n();
			}, s = a ? () => {
				let n = a(o, (t) => ya(e, t));
				n && (t.bum || (t.bum = [])).push(n);
			} : o;
			u ? s() : p().then(() => !t.isUnmounted && s());
		},
		get __asyncResolved() {
			return u;
		},
		setup() {
			let e = Cc;
			if (Li(e), u) return () => Sa(u, e);
			let t = (t) => {
				l = null, lr(t, e, 13, !r);
			};
			if (s && e.suspense || Ac) return p().then((t) => () => Sa(t, e)).catch((e) => (t(e), () => r ? W(r, { error: e }) : null));
			let a = /* @__PURE__ */ xn(!1), c = /* @__PURE__ */ xn(), d = /* @__PURE__ */ xn(!!i), f, m;
			return za(() => {
				f != null && clearTimeout(f), m != null && clearTimeout(m);
			}), i && (m = setTimeout(() => {
				e.isUnmounted || (d.value = !1);
			}, i)), o != null && (f = setTimeout(() => {
				if (!e.isUnmounted && !a.value && !c.value) {
					let e = /* @__PURE__ */ Error(`Async component timed out after ${o}ms.`);
					t(e), c.value = e;
				}
			}, o)), p().then(() => {
				e.isUnmounted || (a.value = !0, e.parent && Ca(e.parent.vnode) && e.parent.update());
			}).catch((n) => {
				e.isUnmounted ? l = null : (t(n), c.value = n);
			}), () => {
				if (a.value && u) return Sa(u, e);
				if (c.value && r) return W(r, { error: c.value });
				if (n && !d.value) return Sa(n, e);
			};
		}
	});
}
function Sa(e, t) {
	let { ref: n, props: r, children: i, ce: a } = t.vnode, o = W(e, r, i);
	return o.ref = n, o.ce = a, delete t.vnode.ce, o;
}
var Ca = (e) => e.type.__isKeepAlive, wa = {
	name: "KeepAlive",
	__isKeepAlive: !0,
	props: {
		include: [
			String,
			RegExp,
			Array
		],
		exclude: [
			String,
			RegExp,
			Array
		],
		max: [String, Number]
	},
	setup(e, { slots: t }) {
		let n = wc(), r = n.ctx;
		if (!r.renderer) return () => {
			let e = t.default && t.default();
			return e && e.length === 1 ? e[0] : e;
		};
		let i = /* @__PURE__ */ new Map(), a = /* @__PURE__ */ new Set(), o = null;
		__VUE_PROD_DEVTOOLS__ && (n.__v_cache = i);
		let s = n.suspense, { renderer: { p: c, m: l, um: u, o: { createElement: d } } } = r, f = d("div");
		r.activate = (e, t, n, r, i) => {
			let a = e.component;
			l(e, t, n, 0, s), c(a.vnode, e, t, n, a, s, r, e.slotScopeIds, i), V(() => {
				a.isDeactivated = !1, a.a && de(a.a);
				let t = e.props && e.props.onVnodeMounted;
				t && yc(t, a.parent, e);
			}, s), __VUE_PROD_DEVTOOLS__ && Pr(a);
		}, r.deactivate = (e) => {
			let t = e.component;
			js(t.m), js(t.a), l(e, f, null, 1, s), V(() => {
				t.da && de(t.da);
				let n = e.props && e.props.onVnodeUnmounted;
				n && yc(n, t.parent, e), t.isDeactivated = !0;
			}, s), __VUE_PROD_DEVTOOLS__ && Pr(t);
		};
		function p(e) {
			Aa(e), u(e, n, s, !0);
		}
		function m(e) {
			i.forEach((t, n) => {
				let r = Wc(ba(t) ? t.type.__asyncResolved || {} : t.type);
				r && !e(r) && h(n);
			});
		}
		function h(e) {
			let t = i.get(e);
			t && (!o || !ic(t, o)) ? p(t) : o && Aa(o), i.delete(e), a.delete(e);
		}
		ni(() => [e.include, e.exclude], ([e, t]) => {
			e && m((t) => Ta(e, t)), t && m((e) => !Ta(t, e));
		}, {
			flush: "post",
			deep: !0
		});
		let g = null, _ = () => {
			g != null && (Ns(n.subTree.type) ? V(() => {
				let e = ja(n.subTree);
				e.component && i.set(g, e);
			}, n.subTree.suspense) : i.set(g, ja(n.subTree)));
		};
		return Fa(_), La(_), Ra(() => {
			i.forEach((e) => {
				let { subTree: t, suspense: r } = n, i = ja(t);
				if (e.type === i.type && e.key === i.key) {
					Aa(i);
					let e = i.component.da;
					e && V(e, r);
				} else p(e);
			});
		}), () => {
			if (g = null, !t.default) return o = null;
			let n = t.default(), r = n[0];
			if (n.length > 1) return o = null, n;
			if (!rc(r) || !(r.shapeFlag & 4) && !(r.shapeFlag & 128)) return o = null, r;
			let s = ja(r);
			if (s.type === U) return o = null, s;
			let c = s.type, l = Wc(ba(s) ? s.type.__asyncResolved || {} : c), { include: u, exclude: d, max: f } = e;
			if (u && (!l || !Ta(u, l)) || d && l && Ta(d, l)) return s.shapeFlag &= -257, o = s, r;
			let p = s.key == null ? c : s.key, m = i.get(p);
			return s.el && (s = dc(s), r.shapeFlag & 128 && (r.ssContent = s)), g = p, m ? (s.el = m.el, s.component = m.component, s.transition && Ni(s, s.transition), s.shapeFlag |= 512, a.delete(p), a.add(p)) : (a.add(p), f && a.size > parseInt(f, 10) && h(a.values().next().value)), s.shapeFlag |= 256, o = s, Ns(r.type) ? r : s;
		};
	}
};
function Ta(e, t) {
	return S(e) ? e.some((e) => Ta(e, t)) : O(e) ? e.split(",").includes(t) : E(e) ? (e.lastIndex = 0, e.test(t)) : !1;
}
function Ea(e, t) {
	Oa(e, "a", t);
}
function Da(e, t) {
	Oa(e, "da", t);
}
function Oa(e, t, n = Cc) {
	let r = e.__wdc || (e.__wdc = () => {
		let t = n;
		for (; t;) {
			if (t.isDeactivated) return;
			t = t.parent;
		}
		return e();
	});
	if (Ma(t, r, n), n) {
		let e = n.parent;
		for (; e && e.parent;) Ca(e.parent.vnode) && ka(r, t, n, e), e = e.parent;
	}
}
function ka(e, t, n, r) {
	let i = Ma(t, e, r, !0);
	za(() => {
		y(r[t], i);
	}, n);
}
function Aa(e) {
	e.shapeFlag &= -257, e.shapeFlag &= -513;
}
function ja(e) {
	return e.shapeFlag & 128 ? e.ssContent : e;
}
function Ma(e, t, n = Cc, r = !1) {
	if (n) {
		let i = n[e] || (n[e] = []), a = t.__weh || (t.__weh = (...r) => {
			pt();
			let i = Dc(n), a = cr(t, n, e, r);
			return i(), mt(), a;
		});
		return r ? i.unshift(a) : i.push(a), a;
	}
}
var Na = (e) => (t, n = Cc) => {
	(!Ac || e === "sp") && Ma(e, (...e) => t(...e), n);
}, Pa = Na("bm"), Fa = Na("m"), Ia = Na("bu"), La = Na("u"), Ra = Na("bum"), za = Na("um"), Ba = Na("sp"), Va = Na("rtg"), Ha = Na("rtc");
function Ua(e, t = Cc) {
	Ma("ec", e, t);
}
var Wa = "components", Ga = "directives";
function Ka(e, t) {
	return Xa(Wa, e, !0, t) || e;
}
var qa = /* @__PURE__ */ Symbol.for("v-ndc");
function Ja(e) {
	return O(e) ? Xa(Wa, e, !1) || e : e || qa;
}
function Ya(e) {
	return Xa(Ga, e);
}
function Xa(e, t, n = !0, r = !1) {
	let i = B || Cc;
	if (i) {
		let n = i.type;
		if (e === Wa) {
			let e = Wc(n, !1);
			if (e && (e === t || e === M(t) || e === le(M(t)))) return n;
		}
		let a = Za(i[e] || n[e], t) || Za(i.appContext[e], t);
		return !a && r ? n : a;
	}
}
function Za(e, t) {
	return e && (e[t] || e[M(t)] || e[le(M(t))]);
}
function Qa(e, t, n, r) {
	let i, a = n && n[r], o = S(e);
	if (o || O(e)) {
		let n = o && /* @__PURE__ */ mn(e), r = !1, s = !1;
		n && (r = !/* @__PURE__ */ gn(e), s = /* @__PURE__ */ hn(e), e = Ot(e)), i = Array(e.length);
		for (let n = 0, o = e.length; n < o; n++) i[n] = t(r ? s ? bn(yn(e[n])) : yn(e[n]) : e[n], n, void 0, a && a[n]);
	} else if (typeof e == "number") {
		i = Array(e);
		for (let n = 0; n < e; n++) i[n] = t(n + 1, n, void 0, a && a[n]);
	} else if (A(e)) {
		if (e[Symbol.iterator]) i = Array.from(e, (e, n) => t(e, n, void 0, a && a[n]));
		else {
			let n = Object.keys(e);
			i = Array(n.length);
			for (let r = 0, o = n.length; r < o; r++) {
				let o = n[r];
				i[r] = t(e[o], o, r, a && a[r]);
			}
		}
	} else i = [];
	return n && (n[r] = i), i;
}
function $a(e, t) {
	for (let n = 0; n < t.length; n++) {
		let r = t[n];
		if (S(r)) for (let t = 0; t < r.length; t++) e[r[t].name] = r[t].fn;
		else r && (e[r.name] = r.key ? (...e) => {
			let t = r.fn(...e);
			return t && (t.key = r.key), t;
		} : r.fn);
	}
	return e;
}
function eo(e, t, n, r, i, a) {
	if (n ?? (n = {}), B.ce || B.parent && ba(B.parent) && B.parent.ce) {
		let e = a != null && n.key == null ? v({}, n, { key: a }) : n, i = Object.keys(e).length > 0;
		return t !== "default" && (e.name = t), Xs(), nc(H, null, [W("slot", e, r && r())], i ? -2 : 64);
	}
	let o = e[t];
	o && o._c && (o._d = !1);
	let s = Js.length;
	Xs();
	let c;
	try {
		let i = o && to(o(n)), s = n.key || a || i && i.key;
		c = nc(H, { key: (s && !k(s) ? s : `_${t}`) + (!i && r ? "_fb" : "") }, i || (r ? r() : []), i && e._ === 1 ? 64 : -2);
	} catch (e) {
		for (let e = Js.length; e > s; e--) Zs();
		throw e;
	} finally {
		o && o._c && (o._d = !0);
	}
	return !i && c.scopeId && (c.slotScopeIds = [c.scopeId + "-s"]), c;
}
function to(e) {
	return e.some((e) => !rc(e) || !(e.type === U || e.type === H && !to(e.children))) ? e : null;
}
function no(e, t) {
	let n = {};
	for (let r in e) n[t && /[A-Z]/.test(r) ? `on:${r}` : ue(r)] = e[r];
	return n;
}
var ro = (e) => e ? kc(e) ? Vc(e) : ro(e.parent) : null, io = /* @__PURE__ */ v(/* @__PURE__ */ Object.create(null), {
	$: (e) => e,
	$el: (e) => e.vnode.el,
	$data: (e) => e.data,
	$props: (e) => e.props,
	$attrs: (e) => e.attrs,
	$slots: (e) => e.slots,
	$refs: (e) => e.refs,
	$parent: (e) => ro(e.parent),
	$root: (e) => ro(e.root),
	$host: (e) => e.ce,
	$emit: (e) => e.emit,
	$options: (e) => __VUE_OPTIONS_API__ ? ko(e) : e.type,
	$forceUpdate: (e) => e.f || (e.f = () => {
		br(e.update);
	}),
	$nextTick: (e) => e.n || (e.n = vr.bind(e.proxy)),
	$watch: (e) => __VUE_OPTIONS_API__ ? ii.bind(e) : m
}), ao = (e, t) => e !== f && !e.__isScriptSetup && x(e, t), oo = {
	get({ _: e }, t) {
		if (t === "__v_skip") return !0;
		let { ctx: n, setupState: r, data: i, props: a, accessCache: o, type: s, appContext: c } = e;
		if (t[0] !== "$") {
			let e = o[t];
			if (e !== void 0) switch (e) {
				case 1: return r[t];
				case 2: return i[t];
				case 4: return n[t];
				case 3: return a[t];
			}
			else if (ao(r, t)) return o[t] = 1, r[t];
			else if (__VUE_OPTIONS_API__ && i !== f && x(i, t)) return o[t] = 2, i[t];
			else if (x(a, t)) return o[t] = 3, a[t];
			else if (n !== f && x(n, t)) return o[t] = 4, n[t];
			else (!__VUE_OPTIONS_API__ || wo) && (o[t] = 0);
		}
		let l = io[t], u, d;
		if (l) return t === "$attrs" && wt(e.attrs, "get", ""), l(e);
		if ((u = s.__cssModules) && (u = u[t])) return u;
		if (n !== f && x(n, t)) return o[t] = 4, n[t];
		if (d = c.config.globalProperties, x(d, t)) return d[t];
	},
	set({ _: e }, t, n) {
		let { data: r, setupState: i, ctx: a } = e;
		return ao(i, t) ? (i[t] = n, !0) : __VUE_OPTIONS_API__ && r !== f && x(r, t) ? (r[t] = n, !0) : x(e.props, t) || t[0] === "$" && t.slice(1) in e ? !1 : (a[t] = n, !0);
	},
	has({ _: { data: e, setupState: t, accessCache: n, ctx: r, appContext: i, props: a, type: o } }, s) {
		let c;
		return !!(n[s] || __VUE_OPTIONS_API__ && e !== f && s[0] !== "$" && x(e, s) || ao(t, s) || x(a, s) || x(r, s) || x(io, s) || x(i.config.globalProperties, s) || (c = o.__cssModules) && c[s]);
	},
	defineProperty(e, t, n) {
		return n.get == null ? x(n, "value") && this.set(e, t, n.value, null) : e._.accessCache[t] = 0, Reflect.defineProperty(e, t, n);
	}
}, so = /* @__PURE__ */ v({}, oo, {
	get(e, t) {
		if (t !== Symbol.unscopables) return oo.get(e, t, e);
	},
	has(e, t) {
		return t[0] !== "_" && !_e(t);
	}
});
function co() {
	return null;
}
function lo() {
	return null;
}
function uo(e) {}
function fo(e) {}
function po() {
	return null;
}
function mo() {}
function ho(e, t) {
	return null;
}
function go() {
	return vo("useSlots").slots;
}
function _o() {
	return vo("useAttrs").attrs;
}
function vo(e) {
	let t = wc();
	return t.setupContext || (t.setupContext = Bc(t));
}
function yo(e) {
	return S(e) ? e.reduce((e, t) => (e[t] = null, e), {}) : e;
}
function bo(e, t) {
	let n = yo(e);
	for (let e in t) {
		if (e.startsWith("__skip")) continue;
		let r = n[e];
		r ? S(r) || D(r) ? r = n[e] = {
			type: r,
			default: t[e]
		} : r.default = t[e] : r === null && (r = n[e] = { default: t[e] }), r && t[`__skip_${e}`] && (r.skipFactory = !0);
	}
	return n;
}
function xo(e, t) {
	return !e || !t ? e || t : S(e) && S(t) ? e.concat(t) : v({}, yo(e), yo(t));
}
function So(e, t) {
	let n = {};
	for (let r in e) t.includes(r) || Object.defineProperty(n, r, {
		enumerable: !0,
		get: () => e[r]
	});
	return n;
}
function Co(e) {
	let t = wc(), n = Ac, r = e();
	Oc(), n && Ec(!1);
	let i = () => {
		Dc(t), n && Ec(!0);
	}, a = () => {
		wc() !== t && t.scope.off(), Oc(), n && Ec(!1);
	};
	return ee(r) && (r = r.catch((e) => {
		throw i(), Promise.resolve().then(() => Promise.resolve().then(a)), e;
	})), [r, () => {
		i(), Promise.resolve().then(a);
	}];
}
var wo = !0;
function To(e) {
	let t = ko(e), n = e.proxy, r = e.ctx;
	wo = !1, t.beforeCreate && Do(t.beforeCreate, e, "bc");
	let { data: i, computed: a, methods: o, watch: s, provide: c, inject: l, created: u, beforeMount: d, mounted: f, beforeUpdate: p, updated: h, activated: g, deactivated: _, beforeDestroy: v, beforeUnmount: y, destroyed: b, unmounted: x, render: C, renderTracked: w, renderTriggered: T, errorCaptured: E, serverPrefetch: O, expose: k, inheritAttrs: ee, components: te, directives: ne, filters: re } = t;
	if (l && Eo(l, r, null), o) for (let e in o) {
		let t = o[e];
		D(t) && (r[e] = t.bind(n));
	}
	if (i) {
		let t = i.call(n, n);
		A(t) && (e.data = /* @__PURE__ */ ln(t));
	}
	if (wo = !0, a) for (let e in a) {
		let t = a[e], i = qc({
			get: D(t) ? t.bind(n, n) : D(t.get) ? t.get.bind(n, n) : m,
			set: !D(t) && D(t.set) ? t.set.bind(n) : m
		});
		Object.defineProperty(r, e, {
			enumerable: !0,
			configurable: !0,
			get: () => i.value,
			set: (e) => i.value = e
		});
	}
	if (s) for (let e in s) Oo(s[e], r, n, e);
	if (c) {
		let e = D(c) ? c.call(n) : c;
		Reflect.ownKeys(e).forEach((t) => {
			Jr(t, e[t]);
		});
	}
	u && Do(u, e, "c");
	function j(e, t) {
		S(t) ? t.forEach((t) => e(t.bind(n))) : t && e(t.bind(n));
	}
	if (j(Pa, d), j(Fa, f), j(Ia, p), j(La, h), j(Ea, g), j(Da, _), j(Ua, E), j(Ha, w), j(Va, T), j(Ra, y), j(za, x), j(Ba, O), S(k)) {
		if (k.length) {
			let t = e.exposed || (e.exposed = {});
			k.forEach((e) => {
				Object.defineProperty(t, e, {
					get: () => n[e],
					set: (t) => n[e] = t,
					enumerable: !0
				});
			});
		} else e.exposed || (e.exposed = {});
	}
	C && e.render === m && (e.render = C), ee != null && (e.inheritAttrs = ee), te && (e.components = te), ne && (e.directives = ne), O && Li(e);
}
function Eo(e, t, n = m) {
	S(e) && (e = Po(e));
	for (let n in e) {
		let r = e[n], i;
		i = A(r) ? "default" in r ? Yr(r.from || n, r.default, !0) : Yr(r.from || n) : Yr(r), /* @__PURE__ */ z(i) ? Object.defineProperty(t, n, {
			enumerable: !0,
			configurable: !0,
			get: () => i.value,
			set: (e) => i.value = e
		}) : t[n] = i;
	}
}
function Do(e, t, n) {
	cr(S(e) ? e.map((e) => e.bind(t.proxy)) : e.bind(t.proxy), t, n);
}
function Oo(e, t, n, r) {
	let i = r.includes(".") ? ai(n, r) : () => n[r];
	if (O(e)) {
		let n = t[e];
		D(n) && ni(i, n);
	} else if (D(e)) ni(i, e.bind(n));
	else if (A(e)) {
		if (S(e)) e.forEach((e) => Oo(e, t, n, r));
		else {
			let r = D(e.handler) ? e.handler.bind(n) : t[e.handler];
			D(r) && ni(i, r, e);
		}
	}
}
function ko(e) {
	let t = e.type, { mixins: n, extends: r } = t, { mixins: i, optionsCache: a, config: { optionMergeStrategies: o } } = e.appContext, s = a.get(t), c;
	return s ? c = s : !i.length && !n && !r ? c = t : (c = {}, i.length && i.forEach((e) => Ao(c, e, o, !0)), Ao(c, t, o)), A(t) && a.set(t, c), c;
}
function Ao(e, t, n, r = !1) {
	let { mixins: i, extends: a } = t;
	a && Ao(e, a, n, !0), i && i.forEach((t) => Ao(e, t, n, !0));
	for (let i in t) if (!(r && i === "expose")) {
		let r = jo[i] || n && n[i];
		e[i] = r ? r(e[i], t[i]) : t[i];
	}
	return e;
}
var jo = {
	data: Mo,
	props: Lo,
	emits: Lo,
	methods: Io,
	computed: Io,
	beforeCreate: Fo,
	created: Fo,
	beforeMount: Fo,
	mounted: Fo,
	beforeUpdate: Fo,
	updated: Fo,
	beforeDestroy: Fo,
	beforeUnmount: Fo,
	destroyed: Fo,
	unmounted: Fo,
	activated: Fo,
	deactivated: Fo,
	errorCaptured: Fo,
	serverPrefetch: Fo,
	components: Io,
	directives: Io,
	watch: Ro,
	provide: Mo,
	inject: No
};
function Mo(e, t) {
	return t ? e ? function() {
		return v(D(e) ? e.call(this, this) : e, D(t) ? t.call(this, this) : t);
	} : t : e;
}
function No(e, t) {
	return Io(Po(e), Po(t));
}
function Po(e) {
	if (S(e)) {
		let t = {};
		for (let n = 0; n < e.length; n++) t[e[n]] = e[n];
		return t;
	}
	return e;
}
function Fo(e, t) {
	return e ? [...new Set([].concat(e, t))] : t;
}
function Io(e, t) {
	return e ? v(/* @__PURE__ */ Object.create(null), e, t) : t;
}
function Lo(e, t) {
	return e ? S(e) && S(t) ? [.../* @__PURE__ */ new Set([...e, ...t])] : v(/* @__PURE__ */ Object.create(null), yo(e), yo(t ?? {})) : t;
}
function Ro(e, t) {
	if (!e) return t;
	if (!t) return e;
	let n = v(/* @__PURE__ */ Object.create(null), e);
	for (let r in t) n[r] = Fo(e[r], t[r]);
	return n;
}
function zo() {
	return {
		app: null,
		config: {
			isNativeTag: h,
			performance: !1,
			globalProperties: {},
			optionMergeStrategies: {},
			errorHandler: void 0,
			warnHandler: void 0,
			compilerOptions: {}
		},
		mixins: [],
		components: {},
		directives: {},
		provides: /* @__PURE__ */ Object.create(null),
		optionsCache: /* @__PURE__ */ new WeakMap(),
		propsCache: /* @__PURE__ */ new WeakMap(),
		emitsCache: /* @__PURE__ */ new WeakMap()
	};
}
var Bo = 0;
function Vo(e, t) {
	return function(n, r = null) {
		D(n) || (n = v({}, n)), r != null && !A(r) && (r = null);
		let i = zo(), a = /* @__PURE__ */ new WeakSet(), o = [], s = !1, c = i.app = {
			_uid: Bo++,
			_component: n,
			_props: r,
			_container: null,
			_context: i,
			_instance: null,
			version: Qc,
			get config() {
				return i.config;
			},
			set config(e) {},
			use(e, ...t) {
				return a.has(e) || (e && D(e.install) ? (a.add(e), e.install(c, ...t)) : D(e) && (a.add(e), e(c, ...t))), c;
			},
			mixin(e) {
				return __VUE_OPTIONS_API__ && (i.mixins.includes(e) || i.mixins.push(e)), c;
			},
			component(e, t) {
				return t ? (i.components[e] = t, c) : i.components[e];
			},
			directive(e, t) {
				return t ? (i.directives[e] = t, c) : i.directives[e];
			},
			mount(a, o, l) {
				if (!s) {
					let u = c._ceVNode || W(n, r);
					return u.appContext = i, l === !0 ? l = "svg" : l === !1 && (l = void 0), o && t ? t(u, a) : e(u, a, l), s = !0, c._container = a, a.__vue_app__ = c, __VUE_PROD_DEVTOOLS__ && (c._instance = u.component, Mr(c, Qc)), Vc(u.component);
				}
			},
			onUnmount(e) {
				o.push(e);
			},
			unmount() {
				s && (cr(o, c._instance, 16), e(null, c._container), __VUE_PROD_DEVTOOLS__ && (c._instance = null, Nr(c)), delete c._container.__vue_app__);
			},
			provide(e, t) {
				return i.provides[e] = t, c;
			},
			runWithContext(e) {
				let t = Ho;
				Ho = c;
				try {
					return e();
				} finally {
					Ho = t;
				}
			}
		};
		return c;
	};
}
var Ho = null;
function Uo(e, t, n = f) {
	let r = wc(), i = M(t), a = N(t), o = Wo(e, i), s = jn((o, s) => {
		let c, l = f, u;
		return ti(() => {
			let t = e[i];
			P(c, t) && (c = t, s());
		}), {
			get() {
				return o(), n.get ? n.get(c) : c;
			},
			set(e) {
				let o = n.set ? n.set(e) : e;
				if (!P(o, c) && !(l !== f && P(e, l))) return;
				let d = r.vnode.props, p = !!(d && (t in d || i in d || a in d) && (`onUpdate:${t}` in d || `onUpdate:${i}` in d || `onUpdate:${a}` in d));
				p || (c = e, s()), r.emit(`update:${t}`, o), P(e, l) && (P(e, o) && !P(o, u) || p && l !== f && !P(o, c)) && s(), l = e, u = o;
			}
		};
	});
	return s[Symbol.iterator] = () => {
		let e = 0;
		return { next() {
			return e < 2 ? {
				value: e++ ? o || f : s,
				done: !1
			} : { done: !0 };
		} };
	}, s;
}
var Wo = (e, t) => t === "modelValue" || t === "model-value" ? e.modelModifiers : e[`${t}Modifiers`] || e[`${M(t)}Modifiers`] || e[`${N(t)}Modifiers`];
function Go(e, t, ...n) {
	if (e.isUnmounted) return;
	let r = e.vnode.props || f, i = n, a = t.startsWith("update:"), o = a && Wo(r, t.slice(7));
	o && (o.trim && (i = n.map((e) => O(e) ? e.trim() : e)), o.number && (i = i.map(pe))), __VUE_PROD_DEVTOOLS__ && zr(e, t, i);
	let s, c = r[s = ue(t)] || r[s = ue(M(t))];
	!c && a && (c = r[s = ue(N(t))]), c && cr(c, e, 6, i);
	let l = r[s + "Once"];
	if (l) {
		if (!e.emitted) e.emitted = {};
		else if (e.emitted[s]) return;
		e.emitted[s] = !0, cr(l, e, 6, i);
	}
}
var Ko = /* @__PURE__ */ new WeakMap();
function qo(e, t, n = !1) {
	let r = __VUE_OPTIONS_API__ && n ? Ko : t.emitsCache, i = r.get(e);
	if (i !== void 0) return i;
	let a = e.emits, o = {}, s = !1;
	if (__VUE_OPTIONS_API__ && !D(e)) {
		let r = (e) => {
			let n = qo(e, t, !0);
			n && (s = !0, v(o, n));
		};
		!n && t.mixins.length && t.mixins.forEach(r), e.extends && r(e.extends), e.mixins && e.mixins.forEach(r);
	}
	return !a && !s ? (A(e) && r.set(e, null), null) : (S(a) ? a.forEach((e) => o[e] = null) : v(o, a), A(e) && r.set(e, o), o);
}
function Jo(e, t) {
	return !e || !g(t) ? !1 : (t = t.slice(2), t = t === "Once" ? t : t.replace(/Once$/, ""), x(e, t[0].toLowerCase() + t.slice(1)) || x(e, N(t)) || x(e, t));
}
function Yo(e) {
	let { type: t, vnode: n, proxy: r, withProxy: i, propsOptions: [a], slots: o, attrs: s, emit: c, render: l, renderCache: u, props: d, data: f, setupState: p, ctx: m, inheritAttrs: h } = e, g = Vr(e), v, y;
	try {
		if (n.shapeFlag & 4) {
			let e = i || r, t = e;
			v = hc(l.call(t, e, u, d, p, f, m)), y = s;
		} else {
			let e = t;
			v = hc(e.length > 1 ? e(d, {
				attrs: s,
				slots: o,
				emit: c
			}) : e(d, null)), y = t.props ? s : Zo(s);
		}
	} catch (t) {
		Js.length = 0, lr(t, e, 1), v = W(U);
	}
	let b = v;
	if (y && h !== !1) {
		let e = Object.keys(y), { shapeFlag: t } = b;
		e.length && t & 7 && (a && e.some(_) && (y = Qo(y, a)), b = dc(b, y, !1, !0));
	}
	return n.dirs && (b = dc(b, null, !1, !0), b.dirs = b.dirs ? b.dirs.concat(n.dirs) : n.dirs), n.transition && Ni(ci(b.type) && Mi(b) || b, n.transition), v = b, Vr(g), v;
}
function Xo(e, t = !0) {
	let n;
	for (let t = 0; t < e.length; t++) {
		let r = e[t];
		if (rc(r)) {
			if (r.type !== U || r.children === "v-if") {
				if (n) return;
				n = r;
			}
		} else return;
	}
	return n;
}
var Zo = (e) => {
	let t;
	for (let n in e) (n === "class" || n === "style" || g(n)) && ((t || (t = {}))[n] = e[n]);
	return t;
}, Qo = (e, t) => {
	let n = {};
	for (let r in e) (!_(r) || !(r.slice(9) in t)) && (n[r] = e[r]);
	return n;
};
function $o(e, t, n) {
	let { props: r, children: i, component: a } = e, { props: o, children: s, patchFlag: c } = t, l = a.emitsOptions;
	if (t.dirs || t.transition) return !0;
	if (n && c >= 0) {
		if (c & 1024) return !0;
		if (c & 16) return r ? es(r, o, l) : !!o;
		if (c & 8) {
			let e = t.dynamicProps;
			for (let t = 0; t < e.length; t++) {
				let n = e[t];
				if (ts(o, r, n) && !Jo(l, n)) return !0;
			}
		}
	} else return (i || s) && (!s || !s.$stable) ? !0 : r === o ? !1 : r ? !o || es(r, o, l) : !!o;
	return !1;
}
function es(e, t, n) {
	let r = Object.keys(t);
	if (r.length !== Object.keys(e).length) return !0;
	for (let i = 0; i < r.length; i++) {
		let a = r[i];
		if (ts(t, e, a) && !Jo(n, a)) return !0;
	}
	return !1;
}
function ts(e, t, n) {
	let r = e[n], i = t[n];
	return n === "style" && A(r) && A(i) ? !Re(r, i) : r !== i;
}
function ns({ vnode: e, parent: t, suspense: n }, r) {
	for (; t;) {
		let n = t.subTree;
		if (n.suspense && n.suspense.activeBranch === e && (n.suspense.vnode.el = n.el = r, e = n), n === e) (e = t.vnode).el = r, t = t.parent;
		else break;
	}
	n && n.activeBranch === e && (n.vnode.el = r);
}
var rs = {}, is = () => Object.create(rs), as = (e) => Object.getPrototypeOf(e) === rs;
function os(e, t, n, r = !1) {
	let i = {}, a = is();
	e.propsDefaults = /* @__PURE__ */ Object.create(null), cs(e, t, i, a);
	for (let t in e.propsOptions[0]) t in i || (i[t] = void 0);
	e.props = n ? r ? i : /* @__PURE__ */ un(i) : e.type.props ? i : a, e.attrs = a;
}
function ss(e, t, n, r) {
	let { props: i, attrs: a, vnode: { patchFlag: o } } = e, s = /* @__PURE__ */ R(i), [c] = e.propsOptions, l = !1;
	if ((r || o > 0) && !(o & 16)) {
		if (o & 8) {
			let n = e.vnode.dynamicProps;
			for (let r = 0; r < n.length; r++) {
				let o = n[r];
				if (Jo(e.emitsOptions, o)) continue;
				let u = t[o];
				if (c) {
					if (x(a, o)) u !== a[o] && (a[o] = u, l = !0);
					else {
						let t = M(o);
						i[t] = ls(c, s, t, u, e, !1);
					}
				} else u !== a[o] && (a[o] = u, l = !0);
			}
		}
	} else {
		cs(e, t, i, a) && (l = !0);
		let r;
		for (let a in s) (!t || !x(t, a) && ((r = N(a)) === a || !x(t, r))) && (c ? n && (n[a] !== void 0 || n[r] !== void 0) && (i[a] = ls(c, s, a, void 0, e, !0)) : delete i[a]);
		if (a !== s) for (let e in a) (!t || !x(t, e)) && (delete a[e], l = !0);
	}
	l && Tt(e.attrs, "set", "");
}
function cs(e, t, n, r) {
	let [i, a] = e.propsOptions, o = !1, s;
	if (t) for (let c in t) {
		if (ae(c)) continue;
		let l = t[c], u;
		i && x(i, u = M(c)) ? !a || !a.includes(u) ? n[u] = l : (s || (s = {}))[u] = l : Jo(e.emitsOptions, c) || (!(c in r) || l !== r[c]) && (r[c] = l, o = !0);
	}
	if (a) {
		let t = /* @__PURE__ */ R(n), r = s || f;
		for (let o = 0; o < a.length; o++) {
			let s = a[o];
			n[s] = ls(i, t, s, r[s], e, !x(r, s));
		}
	}
	return o;
}
function ls(e, t, n, r, i, a) {
	let o = e[n];
	if (o != null) {
		let e = x(o, "default");
		if (e && r === void 0) {
			let e = o.default;
			if (o.type !== Function && !o.skipFactory && D(e)) {
				let { propsDefaults: a } = i;
				if (n in a) r = a[n];
				else {
					let o = Dc(i);
					r = a[n] = e.call(null, t), o();
				}
			} else r = e;
			i.ce && i.ce._setProp(n, r);
		}
		o[0] && (a && !e ? r = !1 : o[1] && (r === "" || r === N(n)) && (r = !0));
	}
	return r;
}
var us = /* @__PURE__ */ new WeakMap();
function ds(e, t, n = !1) {
	let r = __VUE_OPTIONS_API__ && n ? us : t.propsCache, i = r.get(e);
	if (i) return i;
	let a = e.props, o = {}, s = [], c = !1;
	if (__VUE_OPTIONS_API__ && !D(e)) {
		let r = (e) => {
			c = !0;
			let [n, r] = ds(e, t, !0);
			v(o, n), r && s.push(...r);
		};
		!n && t.mixins.length && t.mixins.forEach(r), e.extends && r(e.extends), e.mixins && e.mixins.forEach(r);
	}
	if (!a && !c) return A(e) && r.set(e, p), p;
	if (S(a)) for (let e = 0; e < a.length; e++) {
		let t = M(a[e]);
		fs(t) && (o[t] = f);
	}
	else if (a) for (let e in a) {
		let t = M(e);
		if (fs(t)) {
			let n = a[e], r = o[t] = S(n) || D(n) ? { type: n } : v({}, n), i = r.type, c = !1, l = !0;
			if (S(i)) for (let e = 0; e < i.length; ++e) {
				let t = i[e], n = D(t) && t.name;
				if (n === "Boolean") {
					c = !0;
					break;
				}
				n === "String" && (l = !1);
			}
			else c = D(i) && i.name === "Boolean";
			r[0] = c, r[1] = l, (c || x(r, "default")) && s.push(t);
		}
	}
	let l = [o, s];
	return A(e) && r.set(e, l), l;
}
function fs(e) {
	return e[0] !== "$" && !ae(e);
}
var ps = (e) => e === "_" || e === "_ctx" || e === "$stable", ms = (e) => S(e) ? e.map(hc) : [hc(e)], hs = (e, t, n) => {
	if (t._n) return t;
	let r = Gr((...e) => ms(t(...e)), n);
	return r._c = !1, r;
}, gs = (e, t, n) => {
	let r = e._ctx;
	for (let n in e) {
		if (ps(n)) continue;
		let i = e[n];
		if (D(i)) t[n] = hs(n, i, r);
		else if (i != null) {
			let e = ms(i);
			t[n] = () => e;
		}
	}
}, _s = (e, t) => {
	let n = ms(t);
	e.slots.default = () => n;
}, vs = (e, t, n) => {
	for (let r in t) (n || !ps(r)) && (e[r] = t[r]);
}, ys = (e, t, n) => {
	let r = e.slots = is();
	if (e.vnode.shapeFlag & 32) {
		let e = t._;
		e ? (vs(r, t, n), n && fe(r, "_", e, !0)) : gs(t, r);
	} else t && _s(e, t);
}, bs = (e, t, n) => {
	let { vnode: r, slots: i } = e, a = !0, o = f;
	if (r.shapeFlag & 32) {
		let e = t._;
		e ? n && e === 1 ? a = !1 : vs(i, t, n) : (a = !t.$stable, gs(t, i)), o = t;
	} else t && (_s(e, t), o = { default: 1 });
	if (a) for (let e in i) !ps(e) && o[e] == null && delete i[e];
};
function xs() {
	typeof __VUE_OPTIONS_API__ != "boolean" && (ge().__VUE_OPTIONS_API__ = !0), typeof __VUE_PROD_DEVTOOLS__ != "boolean" && (ge().__VUE_PROD_DEVTOOLS__ = !1), typeof __VUE_PROD_HYDRATION_MISMATCH_DETAILS__ != "boolean" && (ge().__VUE_PROD_HYDRATION_MISMATCH_DETAILS__ = !1);
}
var V = Us;
function Ss(e) {
	return ws(e);
}
function Cs(e) {
	return ws(e, Yi);
}
function ws(e, t) {
	xs();
	let n = ge();
	n.__VUE__ = !0, __VUE_PROD_DEVTOOLS__ && jr(n.__VUE_DEVTOOLS_GLOBAL_HOOK__, n);
	let { insert: r, remove: i, patchProp: a, createElement: o, createText: s, createComment: c, setText: l, setElementText: u, parentNode: d, nextSibling: h, setScopeId: g = m, insertStaticContent: _ } = e, v = (e, t, n, r = null, i = null, a = null, o = void 0, s = null, c = !!t.dynamicChildren) => {
		if (e === t) return;
		e && !ic(e, t) && (r = me(e), N(e, i, a, !0), e = null), t.patchFlag === -2 && (c = !1, t.dynamicChildren = null), t.dynamicChildren && e && e.dynamicChildren && e.dynamicChildren.hasOnce && (t.dynamicChildren === p && (t.dynamicChildren = []), t.dynamicChildren.hasOnce = !0);
		let { type: l, ref: u, shapeFlag: d } = t;
		switch (l) {
			case Ks:
				y(e, t, n, r);
				break;
			case U:
				b(e, t, n, r);
				break;
			case qs:
				e ?? x(t, n, r, o);
				break;
			case H:
				ee(e, t, n, r, i, a, o, s, c);
				break;
			default: d & 1 ? w(e, t, n, r, i, a, o, s, c) : d & 6 ? te(e, t, n, r, i, a, o, s, c) : (d & 64 || d & 128) && l.process(e, t, n, r, i, a, o, s, c, ve);
		}
		u != null && i ? Vi(u, e && e.ref, a, t || e, !t) : u == null && e && e.ref != null && Vi(e.ref, null, a, e, !0);
	}, y = (e, t, n, i) => {
		if (e == null) r(t.el = s(t.children), n, i);
		else {
			let n = t.el = e.el;
			t.children !== e.children && l(n, t.children);
		}
	}, b = (e, t, n, i) => {
		e == null ? r(t.el = c(t.children || ""), n, i) : t.el = e.el;
	}, x = (e, t, n, r) => {
		[e.el, e.anchor] = _(e.children, t, n, r, e.el, e.anchor);
	}, S = ({ el: e, anchor: t }, n, i) => {
		let a;
		for (; e && e !== t;) a = h(e), r(e, n, i), e = a;
		r(t, n, i);
	}, C = ({ el: e, anchor: t }) => {
		let n;
		for (; e && e !== t;) n = h(e), i(e), e = n;
		i(t);
	}, w = (e, t, n, r, i, a, o, s, c) => {
		if (t.type === "svg" ? o = "svg" : t.type === "math" && (o = "mathml"), e == null) T(t, n, r, i, a, o, s, c);
		else {
			let n = e.el && e.el._isVueCE ? e.el : null;
			try {
				n && n._beginPatch(), O(e, t, i, a, o, s, c);
			} finally {
				n && n._endPatch();
			}
		}
	}, T = (e, t, n, i, s, c, l, d) => {
		let f, p, { props: m, shapeFlag: h, transition: g, dirs: _ } = e;
		if (f = e.el = o(e.type, c, m && m.is, m), h & 8 ? u(f, e.children) : h & 16 && D(e.children, f, null, i, s, Ts(e, c), l, d), _ && qr(e, null, i, "created"), E(f, e, e.scopeId, l, i), m) {
			for (let e in m) e !== "value" && !ae(e) && a(f, e, null, m[e], c, i);
			"value" in m && a(f, "value", null, m.value, c), (p = m.onVnodeBeforeMount) && yc(p, i, e);
		}
		__VUE_PROD_DEVTOOLS__ && (fe(f, "__vnode", e, !0), fe(f, "__vueParentComponent", i, !0)), _ && qr(e, null, i, "beforeMount");
		let v = Ds(s, g);
		v && g.beforeEnter(f), r(f, t, n), ((p = m && m.onVnodeMounted) || v || _) && V(() => {
			try {
				p && yc(p, i, e), v && g.enter(f), _ && qr(e, null, i, "mounted");
			} finally {}
		}, s);
	}, E = (e, t, n, r, i) => {
		if (n && g(e, n), r) for (let t = 0; t < r.length; t++) g(e, r[t]);
		if (i) {
			let n = i.subTree;
			if (t === n || Ns(n.type) && (n.ssContent === t || n.ssFallback === t)) {
				let t = i.vnode;
				E(e, t, t.scopeId, t.slotScopeIds, i.parent);
			}
		}
	}, D = (e, t, n, r, i, a, o, s, c = 0) => {
		for (let l = c; l < e.length; l++) {
			let c = e[l] = s ? gc(e[l]) : hc(e[l]);
			v(null, c, t, n, r, i, a, o, s);
		}
	}, O = (e, t, n, r, i, o, s) => {
		let c = t.el = e.el;
		__VUE_PROD_DEVTOOLS__ && (c.__vnode = t);
		let { patchFlag: l, dynamicChildren: d, dirs: p } = t;
		l |= e.patchFlag & 16;
		let m = e.props || f, h = t.props || f, g;
		if (n && Es(n, !1), (g = h.onVnodeBeforeUpdate) && yc(g, n, t, e), p && qr(t, e, n, "beforeUpdate"), n && Es(n, !0), d && (!e.dynamicChildren || e.dynamicChildren.length !== d.length) && (l = 0, s = !1, d = null), (m.innerHTML && h.innerHTML == null || m.textContent && h.textContent == null) && u(c, ""), d ? k(e.dynamicChildren, d, c, n, r, Ts(t, i), o) : s || oe(e, t, c, null, n, r, Ts(t, i), o, !1), l > 0) {
			if (l & 16) A(c, m, h, n, i);
			else if (l & 2 && m.class !== h.class && a(c, "class", null, h.class, i), l & 4 && a(c, "style", m.style, h.style, i), l & 8) {
				let e = t.dynamicProps;
				for (let t = 0; t < e.length; t++) {
					let r = e[t], o = m[r], s = h[r];
					(s !== o || r === "value") && a(c, r, o, s, i, n);
				}
			}
			l & 1 && e.children !== t.children && u(c, t.children);
		} else !s && d == null && A(c, m, h, n, i);
		((g = h.onVnodeUpdated) || p) && V(() => {
			g && yc(g, n, t, e), p && qr(t, e, n, "updated");
		}, r);
	}, k = (e, t, n, r, i, a, o) => {
		for (let s = 0; s < t.length; s++) {
			let c = e[s], l = t[s], u = c.el && (c.type === H || !ic(c, l) || c.shapeFlag & 198) ? d(c.el) : n;
			v(c, l, u, null, r, i, a, o, !0);
		}
	}, A = (e, t, n, r, i) => {
		if (t !== n) {
			if (t !== f) for (let o in t) !ae(o) && !(o in n) && a(e, o, t[o], null, i, r);
			for (let o in n) {
				if (ae(o)) continue;
				let s = n[o], c = t[o];
				s !== c && o !== "value" && a(e, o, c, s, i, r);
			}
			"value" in n && a(e, "value", t.value, n.value, i);
		}
	}, ee = (e, t, n, i, a, o, c, l, u) => {
		let d = t.el = e ? e.el : s(""), f = t.anchor = e ? e.anchor : s(""), { patchFlag: p, dynamicChildren: m, slotScopeIds: h } = t;
		h && (l = l ? l.concat(h) : h), e == null ? (r(d, n, i), r(f, n, i), D(t.children || [], n, f, a, o, c, l, u)) : p > 0 && p & 64 && m && e.dynamicChildren && e.dynamicChildren.length === m.length ? (k(e.dynamicChildren, m, n, a, o, c, l), (t.key != null || a && t === a.subTree) && Os(e, t, !0)) : oe(e, t, n, f, a, o, c, l, u);
	}, te = (e, t, n, r, i, a, o, s, c) => {
		t.slotScopeIds = s, e == null ? t.shapeFlag & 512 ? i.ctx.activate(t, n, r, o, c) : ne(t, n, r, i, a, o, c) : re(e, t, c);
	}, ne = (e, t, n, r, i, a, o) => {
		let s = e.component = Sc(e, r, i);
		if (Ca(e) && (s.ctx.renderer = ve), jc(s, !1, o), s.asyncDep) {
			if (i && i.registerDep(s, j, o), !e.el) {
				let r = s.subTree = W(U);
				b(null, r, t, n), e.placeholder = r.el;
			}
		} else j(s, e, t, n, i, a, o);
	}, re = (e, t, n) => {
		let r = t.component = e.component;
		if ($o(e, t, n)) {
			if (r.asyncDep && !r.asyncResolved) {
				t.el = e.el, ie(r, t, n);
				return;
			}
			r.next = t, r.update();
		} else t.el = e.el, r.vnode = t;
	}, j = (e, t, n, r, i, a, o) => {
		let s = () => {
			if (e.isMounted) {
				let { next: t, bu: n, u: r, parent: s, vnode: c } = e;
				{
					let n = As(e);
					if (n) {
						t && (t.el = c.el, ie(e, t, o)), n.asyncDep.then(() => {
							V(() => {
								e.isUnmounted || l();
							}, i);
						});
						return;
					}
				}
				let u = t, f;
				Es(e, !1), t ? (t.el = c.el, ie(e, t, o)) : t = c, n && de(n), (f = t.props && t.props.onVnodeBeforeUpdate) && yc(f, s, t, c), Es(e, !0);
				let p = Yo(e), m = e.subTree;
				e.subTree = p, v(m, p, d(m.el), me(m), e, i, a), t.el = p.el, u === null && ns(e, p.el), r && V(r, i), (f = t.props && t.props.onVnodeUpdated) && V(() => yc(f, s, t, c), i), __VUE_PROD_DEVTOOLS__ && Fr(e);
			} else {
				let o, { el: s, props: c } = t, { bm: l, m: u, parent: d, root: f, type: p } = e, m = ba(t);
				if (Es(e, !1), l && de(l), !m && (o = c && c.onVnodeBeforeMount) && yc(o, d, t), Es(e, !0), s && be) {
					let t = () => {
						e.subTree = Yo(e), be(s, e.subTree, e, i, null);
					};
					m && p.__asyncHydrate ? p.__asyncHydrate(s, e, t) : t();
				} else {
					f.ce && f.ce._hasShadowRoot() && f.ce._injectChildStyle(p, e.parent ? e.parent.type : void 0);
					let o = e.subTree = Yo(e);
					v(null, o, n, r, e, i, a), t.el = o.el;
				}
				if (u && V(u, i), !m && (o = c && c.onVnodeMounted)) {
					let e = t;
					V(() => yc(o, d, e), i);
				}
				(t.shapeFlag & 256 || d && ba(d.vnode) && d.vnode.shapeFlag & 256) && e.a && V(e.a, i), e.isMounted = !0, __VUE_PROD_DEVTOOLS__ && Pr(e), t = n = r = null;
			}
		};
		e.scope.on();
		let c = e.effect = new Xe(s);
		e.scope.off();
		let l = e.update = c.run.bind(c), u = e.job = c.runIfDirty.bind(c);
		u.i = e, u.id = e.uid, c.scheduler = () => br(u), Es(e, !0), l();
	}, ie = (e, t, n) => {
		t.component = e;
		let r = e.vnode.props;
		e.vnode = t, e.next = null, ss(e, t.props, r, n), bs(e, t.children, n), pt(), Cr(e), mt();
	}, oe = (e, t, n, r, i, a, o, s, c = !1) => {
		let l = e && e.children, d = e ? e.shapeFlag : 0, f = t.children, { patchFlag: p, shapeFlag: m } = t;
		if (p > 0) {
			if (p & 128) {
				M(l, f, n, r, i, a, o, s, c);
				return;
			}
			if (p & 256) {
				se(l, f, n, r, i, a, o, s, c);
				return;
			}
		}
		m & 8 ? (d & 16 && pe(l, i, a), f !== l && u(n, f)) : d & 16 ? m & 16 ? M(l, f, n, r, i, a, o, s, c) : pe(l, i, a, !0) : (d & 8 && u(n, ""), m & 16 && D(f, n, r, i, a, o, s, c));
	}, se = (e, t, n, r, i, a, o, s, c) => {
		e = e || p, t = t || p;
		let l = e.length, u = t.length, d = Math.min(l, u), f = 0;
		for (; f < d; f++) {
			let r = t[f] = c ? gc(t[f]) : hc(t[f]);
			v(e[f], r, n, null, i, a, o, s, c);
		}
		l > u ? pe(e, i, a, !0, !1, d) : D(t, n, r, i, a, o, s, c, d);
	}, M = (e, t, n, r, i, a, o, s, c) => {
		let l = 0, u = t.length, d = e.length - 1, f = u - 1;
		for (; l <= d && l <= f;) {
			let r = e[l], u = t[l] = c ? gc(t[l]) : hc(t[l]);
			if (ic(r, u)) v(r, u, n, null, i, a, o, s, c);
			else break;
			l++;
		}
		for (; l <= d && l <= f;) {
			let r = e[d], l = t[f] = c ? gc(t[f]) : hc(t[f]);
			if (ic(r, l)) v(r, l, n, null, i, a, o, s, c);
			else break;
			d--, f--;
		}
		if (l > d) {
			if (l <= f) {
				let e = f + 1, d = e < u ? t[e].el : r;
				for (; l <= f;) v(null, t[l] = c ? gc(t[l]) : hc(t[l]), n, d, i, a, o, s, c), l++;
			}
		} else if (l > f) for (; l <= d;) N(e[l], i, a, !0), l++;
		else {
			let m = l, h = l, g = /* @__PURE__ */ new Map();
			for (l = h; l <= f; l++) {
				let e = t[l] = c ? gc(t[l]) : hc(t[l]);
				e.key != null && g.set(e.key, l);
			}
			let _, y = 0, b = f - h + 1, x = !1, S = 0, C = Array(b);
			for (l = 0; l < b; l++) C[l] = 0;
			for (l = m; l <= d; l++) {
				let r = e[l];
				if (y >= b) {
					N(r, i, a, !0);
					continue;
				}
				let u;
				if (r.key != null) u = g.get(r.key);
				else for (_ = h; _ <= f; _++) if (C[_ - h] === 0 && ic(r, t[_])) {
					u = _;
					break;
				}
				u === void 0 ? N(r, i, a, !0) : (C[u - h] = l + 1, u >= S ? S = u : x = !0, v(r, t[u], n, null, i, a, o, s, c), y++);
			}
			let w = x ? ks(C) : p;
			for (_ = w.length - 1, l = b - 1; l >= 0; l--) {
				let e = h + l, d = t[e], f = t[e + 1], p = e + 1 < u ? f.el || Ms(f) : r;
				C[l] === 0 ? v(null, d, n, p, i, a, o, s, c) : x && (_ < 0 || l !== w[_] ? ce(d, n, p, 2) : _--);
			}
		}
	}, ce = (e, t, n, a, o = null) => {
		let { el: s, type: c, transition: l, children: u, shapeFlag: d } = e;
		if (d & 6) ce(e.component.subTree, t, n, a);
		else if (d & 128) e.suspense.move(t, n, a);
		else if (d & 64) c.move(e, t, n, ve);
		else if (c === H) {
			r(s, t, n);
			for (let e = 0; e < u.length; e++) ce(u[e], t, n, a);
			r(e.anchor, t, n);
		} else if (c === qs) S(e, t, n);
		else if (a !== 2 && d & 1 && l) {
			if (a === 0) l.persisted && !s[bi] ? r(s, t, n) : (l.beforeEnter(s), r(s, t, n), V(() => l.enter(s), o));
			else {
				let { leave: a, delayLeave: o, afterLeave: c } = l, u = () => {
					e.ctx.isUnmounted ? i(s) : r(s, t, n);
				}, d = () => {
					let e = s._isLeaving || !!s[bi];
					s._isLeaving && s[bi](!0), l.persisted && !e ? u() : a(s, () => {
						u(), c && c();
					});
				};
				o ? o(s, u, d) : d();
			}
		} else r(s, t, n);
	}, N = (e, t, n, r = !1, i = !1) => {
		let { type: a, props: o, ref: s, children: c, dynamicChildren: l, shapeFlag: u, patchFlag: d, dirs: f, cacheIndex: p, memo: m } = e;
		if ((d === -2 || l && l.hasOnce) && (i = !1), s != null && (pt(), Vi(s, null, n, e, !0), mt()), p != null && (!e.ctx || e.ctx === t) && (t.renderCache[p] = void 0), u & 256) {
			t.ctx.deactivate(e);
			return;
		}
		let h = u & 1 && f, g = !ba(e), _;
		if (g && (_ = o && o.onVnodeBeforeUnmount) && yc(_, t, e), u & 6) P(e.component, n, r);
		else {
			if (u & 128) {
				e.suspense.unmount(n, r);
				return;
			}
			h && qr(e, null, t, "beforeUnmount"), u & 64 ? e.type.remove(e, t, n, ve, r) : l && !l.hasOnce && (a !== H || d > 0 && d & 64) ? pe(l, t, n, !1, !0) : (a === H && d & 384 || !i && u & 16) && pe(c, t, n), r && le(e);
		}
		let v = m != null && p == null;
		(g && (_ = o && o.onVnodeUnmounted) || h || v) && V(() => {
			_ && yc(_, t, e), h && qr(e, null, t, "unmounted"), v && (e.el = null);
		}, n);
	}, le = (e) => {
		let { type: t, el: n, anchor: r, transition: a } = e;
		if (t === H) {
			ue(n, r);
			return;
		}
		if (t === qs) {
			C(e), a && !a.persisted && a.afterLeave && a.afterLeave();
			return;
		}
		let o = () => {
			i(n), a && !a.persisted && a.afterLeave && a.afterLeave();
		};
		if (e.shapeFlag & 1 && a && !a.persisted) {
			let { leave: t, delayLeave: r } = a, i = () => t(n, o);
			r ? r(e.el, o, i) : i();
		} else o();
	}, ue = (e, t) => {
		let n;
		for (; e !== t;) n = h(e), i(e), e = n;
		i(t);
	}, P = (e, t, n) => {
		let { bum: r, scope: i, job: a, subTree: o, um: s, m: c, a: l } = e;
		js(c), js(l), r && de(r), i.stop(), a ? (a.flags |= 8, N(o, e, t, n)) : e.vnode.el && o && (o.transition = e.vnode.transition, N(o, e, t, n)), s && V(s, t), V(() => {
			e.isUnmounted = !0;
		}, t), __VUE_PROD_DEVTOOLS__ && Lr(e);
	}, pe = (e, t, n, r = !1, i = !1, a = 0) => {
		for (let o = a; o < e.length; o++) N(e[o], t, n, r, i);
	}, me = (e) => {
		if (e.shapeFlag & 6) return me(e.component.subTree);
		if (e.shapeFlag & 128) return e.suspense.next();
		let t = h(e.anchor || e.el), n = t && t[si];
		return n ? h(n) : t;
	}, he = !1, _e = (e, t, n) => {
		let r;
		e == null ? t._vnode && (N(t._vnode, null, null, !0), r = t._vnode.component) : v(t._vnode || null, e, t, null, null, null, n), t._vnode = e, he || (he = !0, Cr(r), wr(), he = !1);
	}, ve = {
		p: v,
		um: N,
		m: ce,
		r: le,
		mt: ne,
		mc: D,
		pc: oe,
		pbc: k,
		n: me,
		o: e
	}, ye, be;
	return t && ([ye, be] = t(ve)), {
		render: _e,
		hydrate: ye,
		createApp: Vo(_e, ye)
	};
}
function Ts({ type: e, props: t }, n) {
	return n === "svg" && e === "foreignObject" || n === "mathml" && e === "annotation-xml" && t && t.encoding && t.encoding.includes("html") ? void 0 : n;
}
function Es({ effect: e, job: t }, n) {
	n ? (e.flags |= 32, t.flags |= 4) : (e.flags &= -33, t.flags &= -5);
}
function Ds(e, t) {
	return (!e || e && !e.pendingBranch) && t && !t.persisted;
}
function Os(e, t, n = !1) {
	let r = e.children, i = t.children;
	if (S(r) && S(i)) for (let e = 0; e < r.length; e++) {
		let t = r[e], a = i[e];
		a.shapeFlag & 1 && !a.dynamicChildren && ((a.patchFlag <= 0 || a.patchFlag === 32) && (a = i[e] = gc(i[e]), a.el = t.el), !n && a.patchFlag !== -2 && Os(t, a)), a.type === Ks && (a.patchFlag === -1 && (a = i[e] = gc(a)), a.el = t.el), a.type === U && !a.el && (a.el = t.el);
	}
}
function ks(e) {
	let t = e.slice(), n = [0], r, i, a, o, s, c = e.length;
	for (r = 0; r < c; r++) {
		let c = e[r];
		if (c !== 0) {
			if (i = n[n.length - 1], e[i] < c) {
				t[r] = i, n.push(r);
				continue;
			}
			for (a = 0, o = n.length - 1; a < o;) s = a + o >> 1, e[n[s]] < c ? a = s + 1 : o = s;
			c < e[n[a]] && (a > 0 && (t[r] = n[a - 1]), n[a] = r);
		}
	}
	for (a = n.length, o = n[a - 1]; a-- > 0;) n[a] = o, o = t[o];
	return n;
}
function As(e) {
	let t = e.subTree.component;
	if (t) return t.asyncDep && !t.asyncResolved ? t : As(t);
}
function js(e) {
	if (e) for (let t = 0; t < e.length; t++) e[t].flags |= 8;
}
function Ms(e) {
	if (e.placeholder) return e.placeholder;
	let t = e.component;
	return t ? Ms(t.subTree) : null;
}
var Ns = (e) => e.__isSuspense, Ps = 0, Fs = {
	name: "Suspense",
	__isSuspense: !0,
	process(e, t, n, r, i, a, o, s, c, l) {
		if (e == null) Ls(t, n, r, i, a, o, s, c, l);
		else {
			if (a && a.deps > 0 && !e.suspense.isInFallback && !a.isHydrating) {
				t.suspense = e.suspense, t.suspense.vnode = t, t.el = e.el;
				return;
			}
			Rs(e, t, n, r, i, o, s, c, l);
		}
	},
	hydrate: Bs,
	normalize: Vs
};
function Is(e, t) {
	let n = e.props && e.props[t];
	D(n) && n();
}
function Ls(e, t, n, r, i, a, o, s, c) {
	let { p: l, o: { createElement: u } } = c, d = u("div"), f = e.suspense = zs(e, i, r, t, d, n, a, o, s, c);
	l(null, f.pendingBranch = e.ssContent, d, null, r, f, a, o), f.deps > 0 ? (Is(e, "onPending"), Is(e, "onFallback"), l(null, e.ssFallback, t, n, r, null, a, o), Ws(f, e.ssFallback)) : f.resolve(!1, !0);
}
function Rs(e, t, n, r, i, a, o, s, { p: c, um: l, o: { createElement: u } }) {
	let d = t.suspense = e.suspense;
	d.vnode = t, t.el = e.el;
	let f = t.ssContent, p = t.ssFallback, { activeBranch: m, pendingBranch: h, isInFallback: g, isHydrating: _ } = d;
	if (h) d.pendingBranch = f, ic(h, f) ? (d.deps++, c(h, f, _ ? n : d.hiddenContainer, null, i, d, a, o, s), d.deps--, d.deps <= 0 ? d.resolve() : g && !_ && !d.isFallbackMountPending && (c(m, p, n, r, i, null, a, o, s), Ws(d, p))) : (d.pendingId = Ps++, _ ? (d.isHydrating = !1, d.activeBranch = h) : l(h, i, d), d.deps = 0, d.effects.length = 0, d.hiddenContainer = u("div"), g ? (c(null, f, d.hiddenContainer, null, i, d, a, o, s), d.deps <= 0 ? d.resolve() : d.isFallbackMountPending || (c(m, p, n, r, i, null, a, o, s), Ws(d, p))) : m && ic(m, f) ? (c(m, f, n, r, i, d, a, o, s), d.resolve(!0)) : (c(null, f, d.hiddenContainer, null, i, d, a, o, s), d.deps <= 0 && d.resolve()));
	else if (m && ic(m, f)) c(m, f, n, r, i, d, a, o, s), Ws(d, f);
	else if (Is(t, "onPending"), d.pendingBranch = f, d.pendingId = f.shapeFlag & 512 ? f.component.suspenseId : Ps++, c(null, f, d.hiddenContainer, null, i, d, a, o, s), d.deps <= 0) d.resolve();
	else {
		let { timeout: e, pendingId: t } = d;
		e > 0 ? setTimeout(() => {
			d.pendingId === t && d.fallback(p);
		}, e) : e === 0 && d.fallback(p);
	}
}
function zs(e, t, n, r, i, a, o, s, c, l, u = !1) {
	let { p: d, m: f, um: p, n: m, o: { parentNode: h, remove: g } } = l, _, v = Gs(e);
	v && t && t.pendingBranch && (_ = t.pendingId, t.deps++);
	let y = e.props ? me(e.props.timeout) : void 0, b = a, x = {
		vnode: e,
		parent: t,
		parentComponent: n,
		namespace: o,
		container: r,
		hiddenContainer: i,
		deps: 0,
		pendingId: Ps++,
		timeout: typeof y == "number" ? y : -1,
		activeBranch: null,
		isFallbackMountPending: !1,
		pendingBranch: null,
		isInFallback: !u,
		isHydrating: u,
		isUnmounted: !1,
		effects: [],
		resolve(e = !1, n = !1) {
			let { vnode: r, activeBranch: i, pendingBranch: o, pendingId: s, effects: c, parentComponent: l, container: u, isInFallback: d } = x, g = !1;
			if (x.isHydrating) x.isHydrating = !1;
			else if (!e) {
				g = i && o.transition && o.transition.mode === "out-in";
				let e = !1;
				g && (i.transition.afterLeave = () => {
					s === x.pendingId && (f(o, u, a === b && !e ? m(i) : a, 0), Sr(c), d && r.ssFallback && (r.ssFallback.el = null));
				}), i && !x.isFallbackMountPending && (h(i.el) === u && (a = m(i), e = !0), p(i, l, x, !0), !g && d && r.ssFallback && V(() => r.ssFallback.el = null, x)), g || f(o, u, a, 0);
			}
			x.isFallbackMountPending = !1, Ws(x, o), x.pendingBranch = null, x.isInFallback = !1;
			let y = x.parent, S = !1;
			for (; y;) {
				if (y.pendingBranch) {
					for (let e = 0; e < c.length; e++) y.effects.push(c[e]);
					S = !0;
					break;
				}
				y = y.parent;
			}
			!S && !g && Sr(c), x.effects = [], v && t && t.pendingBranch && _ === t.pendingId && (_ = void 0, t.deps--, t.deps === 0 && !n && t.resolve()), Is(r, "onResolve");
		},
		fallback(e) {
			if (!x.pendingBranch) return;
			let { vnode: t, activeBranch: n, parentComponent: r, container: i, namespace: a } = x;
			Is(t, "onFallback");
			let o = m(n), l = () => {
				if (x.isFallbackMountPending = !1, !x.isInFallback) return;
				let e = x.vnode.ssFallback;
				d(null, e, i, o, r, null, a, s, c), Ws(x, e);
			}, u = e.transition && e.transition.mode === "out-in";
			u && (x.isFallbackMountPending = !0, n.transition.afterLeave = l), x.isInFallback = !0, p(n, r, null, !0), u || l();
		},
		move(e, t, n) {
			x.activeBranch && f(x.activeBranch, e, t, n), x.container = e;
		},
		next() {
			return x.activeBranch && m(x.activeBranch);
		},
		registerDep(e, t, n) {
			let r = !!x.pendingBranch;
			r && x.deps++;
			let i = e.vnode.el;
			e.asyncDep.catch((t) => {
				lr(t, e, 0);
			}).then((a) => {
				if (e.isUnmounted || x.isUnmounted || x.pendingId !== e.suspenseId) return;
				if (Oc(), i && !e.scope.active) {
					r && --x.deps === 0 && x.resolve();
					return;
				}
				e.asyncResolved = !0;
				let { vnode: s } = e;
				Nc(e, a, !1), i && (s.el = i);
				let c = !i && e.subTree.el;
				t(e, s, h(i || e.subTree.el), i ? null : m(e.subTree), x, o, n), c && (s.placeholder = null, g(c)), ns(e, s.el), r && --x.deps === 0 && x.resolve();
			});
		},
		unmount(e, t) {
			x.isUnmounted = !0, x.activeBranch && p(x.activeBranch, n, e, t), x.pendingBranch && p(x.pendingBranch, n, e, t);
		}
	};
	return x;
}
function Bs(e, t, n, r, i, a, o, s, c) {
	let l = t.suspense = zs(t, r, n, e.parentNode, document.createElement("div"), null, i, a, o, s, !0), u = c(e, l.pendingBranch = t.ssContent, n, l, a, o);
	return l.deps === 0 && l.resolve(!1, !0), u;
}
function Vs(e) {
	let { shapeFlag: t, children: n } = e, r = t & 32;
	e.ssContent = Hs(r ? n.default : n), e.ssFallback = r ? Hs(n.fallback) : W(U);
}
function Hs(e) {
	let t;
	if (D(e)) {
		let n = Qs && e._c;
		n && (e._d = !1, Xs()), e = e(), n && (e._d = !0, t = Ys, Zs());
	}
	return S(e) && (e = Xo(e)), e = hc(e), t && !e.dynamicChildren && (e.dynamicChildren = t.filter((t) => t !== e)), e;
}
function Us(e, t) {
	t && t.pendingBranch ? S(e) ? t.effects.push(...e) : t.effects.push(e) : Sr(e);
}
function Ws(e, t) {
	e.activeBranch = t;
	let { vnode: n, parentComponent: r } = e, i = t.el;
	for (; !i && t.component;) t = t.component.subTree, i = t.el;
	n.el = i, r && r.subTree === n && (r.vnode.el = i, ns(r, i));
}
function Gs(e) {
	let t = e.props && e.props.suspensible;
	return t != null && t !== !1;
}
var H = /* @__PURE__ */ Symbol.for("v-fgt"), Ks = /* @__PURE__ */ Symbol.for("v-txt"), U = /* @__PURE__ */ Symbol.for("v-cmt"), qs = /* @__PURE__ */ Symbol.for("v-stc"), Js = [], Ys = null;
function Xs(e = !1) {
	Js.push(Ys = e ? null : []);
}
function Zs() {
	Js.pop(), Ys = Js[Js.length - 1] || null;
}
var Qs = 1;
function $s(e, t = !1) {
	Qs += e, e < 0 && Ys && t && (Ys.hasOnce = !0);
}
function ec(e) {
	return e.dynamicChildren = Qs > 0 ? Ys || p : null, Zs(), Qs > 0 && Ys && Ys.push(e), e;
}
function tc(e, t, n, r, i, a) {
	return ec(cc(e, t, n, r, i, a, !0));
}
function nc(e, t, n, r, i) {
	return ec(W(e, t, n, r, i, !0));
}
function rc(e) {
	return e ? e.__v_isVNode === !0 : !1;
}
function ic(e, t) {
	return e.type === t.type && e.key === t.key;
}
function ac(e) {}
var oc = ({ key: e }) => e ?? null, sc = ({ ref: e, ref_key: t, ref_for: n }) => (typeof e == "number" && (e = "" + e), e == null ? null : O(e) || /* @__PURE__ */ z(e) || D(e) ? {
	i: B,
	r: e,
	k: t,
	f: !!n
} : e);
function cc(e, t = null, n = null, r = 0, i = null, a = e === H ? 0 : 1, o = !1, s = !1) {
	let c = {
		__v_isVNode: !0,
		__v_skip: !0,
		type: e,
		props: t,
		key: t && oc(t),
		ref: t && sc(t),
		scopeId: Br,
		slotScopeIds: null,
		children: n,
		component: null,
		suspense: null,
		ssContent: null,
		ssFallback: null,
		dirs: null,
		transition: null,
		el: null,
		anchor: null,
		target: null,
		targetStart: null,
		targetAnchor: null,
		staticCount: 0,
		shapeFlag: a,
		patchFlag: r,
		dynamicProps: i,
		dynamicChildren: null,
		appContext: null,
		ctx: B
	};
	return s ? (_c(c, n), a & 128 && e.normalize(c)) : n && (c.shapeFlag |= O(n) ? 8 : 16), Qs > 0 && !o && Ys && (c.patchFlag > 0 || a & 6) && c.patchFlag !== 32 && Ys.push(c), c;
}
var W = lc;
function lc(e, t = null, n = null, r = 0, i = null, a = !1) {
	if ((!e || e === qa) && (e = U), rc(e)) {
		let r = dc(e, t, !0);
		return n && _c(r, n), Qs > 0 && !a && Ys && (r.shapeFlag & 6 ? Ys[Ys.indexOf(e)] = r : Ys.push(r)), r.patchFlag = -2, r;
	}
	if (Kc(e) && (e = e.__vccOpts), t) {
		t = uc(t);
		let { class: e, style: n } = t;
		e && !O(e) && (t.class = Ce(e)), A(n) && (/* @__PURE__ */ _n(n) && !S(n) && (n = v({}, n)), t.style = ve(n));
	}
	let o = O(e) ? 1 : Ns(e) ? 128 : ci(e) ? 64 : A(e) ? 4 : D(e) ? 2 : 0;
	return cc(e, t, n, r, i, o, a, !0);
}
function uc(e) {
	return e ? /* @__PURE__ */ _n(e) || as(e) ? v({}, e) : e : null;
}
function dc(e, t, n = !1, r = !1) {
	let { props: i, ref: a, patchFlag: o, children: s, transition: c } = e, l = t ? vc(i || {}, t) : i, u = {
		__v_isVNode: !0,
		__v_skip: !0,
		type: e.type,
		props: l,
		key: l && oc(l),
		ref: t && t.ref ? n && a ? S(a) ? a.concat(sc(t)) : [a, sc(t)] : sc(t) : a,
		scopeId: e.scopeId,
		slotScopeIds: e.slotScopeIds,
		children: s,
		target: e.target,
		targetStart: e.targetStart,
		targetAnchor: e.targetAnchor,
		staticCount: e.staticCount,
		shapeFlag: e.shapeFlag,
		patchFlag: t && e.type !== H ? o === -1 ? 16 : o | 16 : o,
		dynamicProps: e.dynamicProps,
		dynamicChildren: e.dynamicChildren,
		appContext: e.appContext,
		dirs: e.dirs,
		transition: c,
		component: e.component,
		suspense: e.suspense,
		ssContent: e.ssContent && dc(e.ssContent),
		ssFallback: e.ssFallback && dc(e.ssFallback),
		placeholder: e.placeholder,
		el: e.el,
		anchor: e.anchor,
		ctx: e.ctx,
		ce: e.ce,
		cacheIndex: e.cacheIndex
	};
	return c && r && Ni(u, c.clone(u)), u;
}
function fc(e = " ", t = 0) {
	return W(Ks, null, e, t);
}
function pc(e, t) {
	let n = W(qs, null, e);
	return n.staticCount = t, n;
}
function mc(e = "", t = !1) {
	return t ? (Xs(), nc(U, null, e)) : W(U, null, e);
}
function hc(e) {
	return e == null || typeof e == "boolean" ? W(U) : S(e) ? W(H, null, e.slice()) : rc(e) ? gc(e) : W(Ks, null, String(e));
}
function gc(e) {
	return e.el === null && e.patchFlag !== -1 || e.memo ? e : dc(e);
}
function _c(e, t) {
	let n = 0, { shapeFlag: r } = e;
	if (t == null) t = null;
	else if (S(t)) n = 16;
	else if (typeof t == "object") {
		if (r & 65) {
			let n = t.default;
			n && (n._c && (n._d = !1), _c(e, n()), n._c && (n._d = !0));
			return;
		}
		{
			n = 32;
			let r = t._;
			!r && !as(t) ? t._ctx = B : r === 3 && B && (B.slots._ === 1 ? t._ = 1 : (t._ = 2, e.patchFlag |= 1024));
		}
	} else if (D(t)) {
		if (r & 65) {
			_c(e, { default: t });
			return;
		}
		t = {
			default: t,
			_ctx: B
		}, n = 32;
	} else t = String(t), r & 64 ? (n = 16, t = [fc(t)]) : n = 8;
	e.children = t, e.shapeFlag |= n;
}
function vc(...e) {
	let t = {};
	for (let n = 0; n < e.length; n++) {
		let r = e[n];
		for (let e in r) if (e === "class") t.class !== r.class && (t.class = Ce([t.class, r.class]));
		else if (e === "style") t.style = ve([t.style, r.style]);
		else if (g(e)) {
			let n = t[e], i = r[e];
			i && n !== i && !(S(n) && n.includes(i)) ? t[e] = n ? [].concat(n, i) : i : i == null && n == null && !_(e) && (t[e] = i);
		} else e !== "" && (t[e] = r[e]);
	}
	return t;
}
function yc(e, t, n, r = null) {
	cr(e, t, 7, [n, r]);
}
var bc = zo(), xc = 0;
function Sc(e, t, n) {
	let r = e.type, i = (t ? t.appContext : e.appContext) || bc, a = {
		uid: xc++,
		vnode: e,
		type: r,
		parent: t,
		appContext: i,
		root: null,
		next: null,
		subTree: null,
		effect: null,
		update: null,
		job: null,
		scope: new Ge(!0),
		render: null,
		proxy: null,
		exposed: null,
		exposeProxy: null,
		withProxy: null,
		provides: t ? t.provides : Object.create(i.provides),
		ids: t ? t.ids : [
			"",
			0,
			0
		],
		accessCache: null,
		renderCache: [],
		components: null,
		directives: null,
		propsOptions: ds(r, i),
		emitsOptions: qo(r, i),
		emit: null,
		emitted: null,
		propsDefaults: f,
		inheritAttrs: r.inheritAttrs,
		ctx: f,
		data: f,
		props: f,
		attrs: f,
		slots: f,
		refs: f,
		setupState: f,
		setupContext: null,
		suspense: n,
		suspenseId: n ? n.pendingId : 0,
		asyncDep: null,
		asyncResolved: !1,
		isMounted: !1,
		isUnmounted: !1,
		isDeactivated: !1,
		bc: null,
		c: null,
		bm: null,
		m: null,
		bu: null,
		u: null,
		um: null,
		bum: null,
		da: null,
		a: null,
		rtg: null,
		rtc: null,
		ec: null,
		sp: null
	};
	return a.ctx = { _: a }, a.root = t ? t.root : a, a.emit = Go.bind(null, a), e.ce && e.ce(a), a;
}
var Cc = null, wc = () => Cc || B, Tc, Ec;
{
	let e = ge(), t = (t, n) => {
		let r;
		return (r = e[t]) || (r = e[t] = []), r.push(n), (e) => {
			r.length > 1 ? r.forEach((t) => t(e)) : r[0](e);
		};
	};
	Tc = t("__VUE_INSTANCE_SETTERS__", (e) => Cc = e), Ec = t("__VUE_SSR_SETTERS__", (e) => Ac = e);
}
var Dc = (e) => {
	let t = Cc;
	return Tc(e), e.scope.on(), () => {
		e.scope.off(), Tc(t);
	};
}, Oc = () => {
	Cc && Cc.scope.off(), Tc(null);
};
function kc(e) {
	return e.vnode.shapeFlag & 4;
}
var Ac = !1;
function jc(e, t = !1, n = !1) {
	t && Ec(t);
	let { props: r, children: i } = e.vnode, a = kc(e);
	os(e, r, a, t), ys(e, i, n || t);
	let o = a ? Mc(e, t) : void 0;
	return t && Ec(!1), o;
}
function Mc(e, t) {
	let n = e.type;
	e.accessCache = /* @__PURE__ */ Object.create(null), e.proxy = new Proxy(e.ctx, oo);
	let { setup: r } = n;
	if (r) {
		pt();
		let n = e.setupContext = r.length > 1 ? Bc(e) : null, i = Dc(e), a = sr(r, e, 0, [e.props, n]), o = ee(a);
		if (mt(), i(), (o || e.sp) && !ba(e) && Li(e), o) {
			if (a.then(Oc, Oc), t) return a.then((n) => {
				Ec(!0);
				try {
					Nc(e, n, t);
				} finally {
					Ec(!1);
				}
			}).catch((t) => {
				lr(t, e, 0);
			});
			e.asyncDep = a;
		} else Nc(e, a, t);
	} else Rc(e, t);
}
function Nc(e, t, n) {
	D(t) ? e.type.__ssrInlineRender ? e.ssrRender = t : e.render = t : A(t) && (__VUE_PROD_DEVTOOLS__ && (e.devtoolsRawSetupState = t), e.setupState = kn(t)), Rc(e, n);
}
var Pc, Fc;
function Ic(e) {
	Pc = e, Fc = (e) => {
		e.render._rc && (e.withProxy = new Proxy(e.ctx, so));
	};
}
var Lc = () => !Pc;
function Rc(e, t, n) {
	let r = e.type;
	if (!e.render) {
		if (!t && Pc && !r.render) {
			let t = r.template || __VUE_OPTIONS_API__ && ko(e).template;
			if (t) {
				let { isCustomElement: n, compilerOptions: i } = e.appContext.config, { delimiters: a, compilerOptions: o } = r, s = v(v({
					isCustomElement: n,
					delimiters: a
				}, i), o);
				r.render = Pc(t, s);
			}
		}
		e.render = r.render || m, Fc && Fc(e);
	}
	if (__VUE_OPTIONS_API__) {
		let t = Dc(e);
		pt();
		try {
			To(e);
		} finally {
			mt(), t();
		}
	}
}
var zc = { get(e, t) {
	return wt(e, "get", ""), e[t];
} };
function Bc(e) {
	return {
		attrs: new Proxy(e.attrs, zc),
		slots: e.slots,
		emit: e.emit,
		expose: (t) => {
			e.exposed = t || {};
		}
	};
}
function Vc(e) {
	return e.exposed ? e.exposeProxy || (e.exposeProxy = new Proxy(kn(vn(e.exposed)), {
		get(t, n) {
			if (n in t) return t[n];
			if (n in io) return io[n](e);
		},
		has(e, t) {
			return t in e || t in io;
		}
	})) : e.proxy;
}
var Hc = /(?:^|[-_])\w/g, Uc = (e) => e.replace(Hc, (e) => e.toUpperCase()).replace(/[-_]/g, "");
function Wc(e, t = !0) {
	return D(e) ? e.displayName || e.name : e.name || t && e.__name;
}
function Gc(e, t, n = !1) {
	let r = Wc(t);
	if (!r && t.__file) {
		let e = t.__file.match(/([^/\\]+)\.\w+$/);
		e && (r = e[1]);
	}
	if (!r && e) {
		let n = (e) => {
			for (let n in e) if (e[n] === t) return n;
		};
		r = n(e.components) || e.parent && n(e.parent.type.components) || n(e.appContext.components);
	}
	return r ? Uc(r) : n ? "App" : "Anonymous";
}
function Kc(e) {
	return D(e) && "__vccOpts" in e;
}
var qc = (e, t) => /* @__PURE__ */ Rn(e, t, Ac);
function Jc(e, t, n) {
	try {
		$s(-1);
		let r = arguments.length;
		return r === 2 ? A(t) && !S(t) ? rc(t) ? W(e, null, [t]) : W(e, t) : W(e, null, t) : (r > 3 ? n = Array.prototype.slice.call(arguments, 2) : r === 3 && rc(n) && (n = [n]), W(e, t, n));
	} finally {
		$s(1);
	}
}
function Yc() {}
function Xc(e, t, n, r) {
	let i = n[r];
	if (i && Zc(i, e)) return i;
	let a = t();
	return a.memo = e.slice(), a.cacheIndex = r, n[r] = a;
}
function Zc(e, t) {
	let n = e.memo;
	if (n.length != t.length) return !1;
	for (let e = 0; e < n.length; e++) if (P(n[e], t[e])) return !1;
	return Qs > 0 && Ys && Ys.push(e), !0;
}
var Qc = "3.5.43", $c = m, el = or, tl = Dr, nl = jr, rl = {
	createComponentInstance: Sc,
	setupComponent: jc,
	renderComponentRoot: Yo,
	setCurrentRenderingInstance: Vr,
	isVNode: rc,
	normalizeVNode: hc,
	getComponentPublicInstance: Vc,
	ensureValidVNode: to,
	pushWarningContext: Yn,
	popWarningContext: Xn
}, il = void 0, al = typeof window < "u" && window.trustedTypes;
if (al) try {
	il = /* @__PURE__ */ al.createPolicy("vue", { createHTML: (e) => e });
} catch {}
var ol = il ? (e) => il.createHTML(e) : (e) => e, sl = "http://www.w3.org/2000/svg", cl = "http://www.w3.org/1998/Math/MathML", ll = typeof document < "u" ? document : null, ul = ll && /* @__PURE__ */ ll.createElement("template"), dl = {
	insert: (e, t, n) => {
		t.insertBefore(e, n || null);
	},
	remove: (e) => {
		let t = e.parentNode;
		t && t.removeChild(e);
	},
	createElement: (e, t, n, r) => {
		let i = t === "svg" ? ll.createElementNS(sl, e) : t === "mathml" ? ll.createElementNS(cl, e) : n ? ll.createElement(e, { is: n }) : ll.createElement(e);
		return e === "select" && r && r.multiple != null && i.setAttribute("multiple", r.multiple), i;
	},
	createText: (e) => ll.createTextNode(e),
	createComment: (e) => ll.createComment(e),
	setText: (e, t) => {
		e.nodeValue = t;
	},
	setElementText: (e, t) => {
		e.textContent = t;
	},
	parentNode: (e) => e.parentNode,
	nextSibling: (e) => e.nextSibling,
	querySelector: (e) => ll.querySelector(e),
	setScopeId(e, t) {
		e.setAttribute(t, "");
	},
	insertStaticContent(e, t, n, r, i, a) {
		let o = n ? n.previousSibling : t.lastChild;
		if (i && (i === a || i.nextSibling)) for (; t.insertBefore(i.cloneNode(!0), n), i !== a && (i = i.nextSibling););
		else {
			ul.innerHTML = ol(r === "svg" ? `<svg>${e}</svg>` : r === "mathml" ? `<math>${e}</math>` : e);
			let i = ul.content;
			if (r === "svg" || r === "mathml") {
				let e = i.firstChild;
				for (; e.firstChild;) i.appendChild(e.firstChild);
				i.removeChild(e);
			}
			t.insertBefore(i, n);
		}
		return [o ? o.nextSibling : t.firstChild, n ? n.previousSibling : t.lastChild];
	}
}, fl = "transition", pl = "animation", ml = /* @__PURE__ */ Symbol("_vtc"), hl = {
	name: String,
	type: String,
	css: {
		type: Boolean,
		default: !0
	},
	duration: [
		String,
		Number,
		Object
	],
	enterFromClass: String,
	enterActiveClass: String,
	enterToClass: String,
	appearFromClass: String,
	appearActiveClass: String,
	appearToClass: String,
	leaveFromClass: String,
	leaveActiveClass: String,
	leaveToClass: String
}, gl = /* @__PURE__ */ v({}, wi, hl), _l = /* @__PURE__ */ ((e) => (e.displayName = "Transition", e.props = gl, e))((e, { slots: t }) => Jc(Oi, bl(e), t)), vl = (e, t = []) => {
	S(e) ? e.forEach((e) => e(...t)) : e && e(...t);
}, yl = (e) => e ? S(e) ? e.some((e) => e.length > 1) : e.length > 1 : !1;
function bl(e) {
	let t = {};
	for (let n in e) n in hl || (t[n] = e[n]);
	if (e.css === !1) return t;
	let { name: n = "v", type: r, duration: i, enterFromClass: a = `${n}-enter-from`, enterActiveClass: o = `${n}-enter-active`, enterToClass: s = `${n}-enter-to`, appearFromClass: c = a, appearActiveClass: l = o, appearToClass: u = s, leaveFromClass: d = `${n}-leave-from`, leaveActiveClass: f = `${n}-leave-active`, leaveToClass: p = `${n}-leave-to` } = e, m = xl(i), h = m && m[0], g = m && m[1], { onBeforeEnter: _, onEnter: y, onEnterCancelled: b, onLeave: x, onLeaveCancelled: S, onBeforeAppear: C = _, onAppear: w = y, onAppearCancelled: T = b } = t, E = (e, t, n, r) => {
		e._enterCancelled = r, wl(e, t ? u : s), wl(e, t ? l : o), n && n();
	}, D = (e, t) => {
		e._isLeaving = !1, wl(e, d), wl(e, p), wl(e, f), t && t();
	}, O = (e) => (t, n) => {
		let i = e ? w : y, o = () => E(t, e, n);
		vl(i, [t, o]), Tl(() => {
			wl(t, e ? c : a), Cl(t, e ? u : s), yl(i) || Dl(t, r, h, o);
		});
	};
	return v(t, {
		onBeforeEnter(e) {
			vl(_, [e]), Cl(e, a), Cl(e, o);
		},
		onBeforeAppear(e) {
			vl(C, [e]), Cl(e, c), Cl(e, l);
		},
		onEnter: O(!1),
		onAppear: O(!0),
		onLeave(e, t) {
			e._isLeaving = !0;
			let n = () => D(e, t);
			Cl(e, d), e._enterCancelled ? (Cl(e, f), jl(e)) : (jl(e), Cl(e, f)), Tl(() => {
				e._isLeaving && (wl(e, d), Cl(e, p), yl(x) || Dl(e, r, g, n));
			}), vl(x, [e, n]);
		},
		onEnterCancelled(e) {
			E(e, !1, void 0, !0), vl(b, [e]);
		},
		onAppearCancelled(e) {
			E(e, !0, void 0, !0), vl(T, [e]);
		},
		onLeaveCancelled(e) {
			D(e), vl(S, [e]);
		}
	});
}
function xl(e) {
	if (e == null) return null;
	if (A(e)) return [Sl(e.enter), Sl(e.leave)];
	{
		let t = Sl(e);
		return [t, t];
	}
}
function Sl(e) {
	return me(e);
}
function Cl(e, t) {
	t.split(/\s+/).forEach((t) => t && e.classList.add(t)), (e[ml] || (e[ml] = /* @__PURE__ */ new Set())).add(t);
}
function wl(e, t) {
	t.split(/\s+/).forEach((t) => t && e.classList.remove(t));
	let n = e[ml];
	n && (n.delete(t), n.size || (e[ml] = void 0));
}
function Tl(e) {
	requestAnimationFrame(() => {
		requestAnimationFrame(e);
	});
}
var El = 0;
function Dl(e, t, n, r) {
	let i = e._endId = ++El, a = () => {
		i === e._endId && r();
	};
	if (n != null) return setTimeout(a, n);
	let { type: o, timeout: s, propCount: c } = Ol(e, t);
	if (!o) return r();
	let l = o + "end", u = 0, d = () => {
		e.removeEventListener(l, f), a();
	}, f = (t) => {
		t.target === e && ++u >= c && d();
	};
	setTimeout(() => {
		u < c && d();
	}, s + 1), e.addEventListener(l, f);
}
function Ol(e, t) {
	let n = window.getComputedStyle(e), r = (e) => (n[e] || "").split(", "), i = r(`${fl}Delay`), a = r(`${fl}Duration`), o = kl(i, a), s = r(`${pl}Delay`), c = r(`${pl}Duration`), l = kl(s, c), u = null, d = 0, f = 0;
	t === fl ? o > 0 && (u = fl, d = o, f = a.length) : t === pl ? l > 0 && (u = pl, d = l, f = c.length) : (d = Math.max(o, l), u = d > 0 ? o > l ? fl : pl : null, f = u ? u === fl ? a.length : c.length : 0);
	let p = u === fl && /\b(?:transform|all)(?:,|$)/.test(r(`${fl}Property`).toString());
	return {
		type: u,
		timeout: d,
		propCount: f,
		hasTransform: p
	};
}
function kl(e, t) {
	for (; e.length < t.length;) e = e.concat(e);
	return Math.max(...t.map((t, n) => Al(t) + Al(e[n])));
}
function Al(e) {
	return e === "auto" ? 0 : Number(e.slice(0, -1).replace(",", ".")) * 1e3;
}
function jl(e) {
	return (e ? e.ownerDocument : document).body.offsetHeight;
}
function Ml(e, t, n) {
	let r = e[ml];
	r && (t = (t ? [t, ...r] : [...r]).join(" ")), t == null ? e.removeAttribute("class") : n ? e.setAttribute("class", t) : e.className = t;
}
var Nl = /* @__PURE__ */ Symbol("_vod"), Pl = /* @__PURE__ */ Symbol("_vsh"), Fl = {
	name: "show",
	beforeMount(e, { value: t }, { transition: n }) {
		e[Nl] = e.style.display === "none" ? "" : e.style.display, n && t ? n.beforeEnter(e) : Il(e, t);
	},
	mounted(e, { value: t }, { transition: n }) {
		n && t && n.enter(e);
	},
	updated(e, { value: t, oldValue: n }, { transition: r }) {
		!t != !n && (r ? t ? (r.beforeEnter(e), Il(e, !0), r.enter(e)) : r.leave(e, () => {
			Il(e, !1);
		}) : Il(e, t));
	},
	beforeUnmount(e, { value: t }) {
		Il(e, t);
	}
};
function Il(e, t) {
	e.style.display = t ? e[Nl] : "none", e[Pl] = !t;
}
function Ll() {
	Fl.getSSRProps = ({ value: e }) => {
		if (!e) return { style: { display: "none" } };
	};
}
var Rl = /* @__PURE__ */ Symbol("");
function zl(e) {
	let t = wc();
	if (!t) return;
	let n = t.ut = (n = e(t.proxy)) => {
		Array.from(document.querySelectorAll(`[data-v-owner="${t.uid}"]`)).forEach((e) => Vl(e, n));
	}, r = () => {
		let r = e(t.proxy);
		t.ce ? Vl(t.ce, r) : Bl(t.subTree, r), n(r);
	};
	Ia(() => {
		Sr(r);
	}), Fa(() => {
		ni(r, m, { flush: "post" });
		let e = new MutationObserver(r);
		e.observe(t.subTree.el.parentNode, { childList: !0 }), za(() => e.disconnect());
	});
}
function Bl(e, t) {
	if (e.shapeFlag & 128) {
		let n = e.suspense;
		e = n.activeBranch, n.pendingBranch && !n.isHydrating && n.effects.push(() => {
			Bl(n.activeBranch, t);
		});
	}
	for (; e.component;) e = e.component.subTree;
	if (e.shapeFlag & 1 && e.el) Vl(e.el, t);
	else if (e.type === H) e.children.forEach((e) => Bl(e, t));
	else if (e.type === qs) {
		let { el: n, anchor: r } = e;
		for (; n && (Vl(n, t), n !== r);) n = n.nextSibling;
	}
}
function Vl(e, t) {
	if (e.nodeType === 1) {
		let n = e.style, r = "";
		for (let e in t) {
			let i = We(t[e]);
			n.setProperty(`--${e}`, i), r += `--${e}: ${i};`;
		}
		n[Rl] = r;
	}
}
var Hl = /(?:^|;)\s*display\s*:/;
function Ul(e, t, n) {
	let r = e.style, i = O(n), a = !1;
	if (n && !i) {
		if (t) {
			if (O(t)) for (let e of t.split(";")) {
				let t = e.slice(0, e.indexOf(":")).trim();
				n[t] ?? Gl(r, t, "");
			}
			else for (let e in t) n[e] ?? Gl(r, e, "");
		}
		for (let i in n) {
			i === "display" && (a = !0);
			let o = n[i];
			o == null ? Gl(r, i, "") : Yl(e, i, !O(t) && t ? t[i] : void 0, o) || Gl(r, i, o);
		}
	} else if (i) {
		if (t !== n) {
			let e = r[Rl];
			e && (n += ";" + e), r.cssText = n, a = Hl.test(n);
		}
	} else t && e.removeAttribute("style");
	Nl in e && (e[Nl] = a ? r.display : "", e[Pl] && (r.display = "none"));
}
var Wl = /\s*!important$/;
function Gl(e, t, n) {
	if (S(n)) n.forEach((n) => Gl(e, t, n));
	else if (n ?? (n = ""), t.startsWith("--")) Wl.test(n) ? e.setProperty(t, n.replace(Wl, ""), "important") : e.setProperty(t, n);
	else {
		let r = Jl(e, t);
		Wl.test(n) ? e.setProperty(N(r), n.replace(Wl, ""), "important") : e[r] = n;
	}
}
var Kl = [
	"Webkit",
	"Moz",
	"ms"
], ql = {};
function Jl(e, t) {
	let n = ql[t];
	if (n) return n;
	let r = M(t);
	if (r !== "filter" && r in e) return ql[t] = r;
	r = le(r);
	for (let n = 0; n < Kl.length; n++) {
		let i = Kl[n] + r;
		if (i in e) return ql[t] = i;
	}
	return t;
}
function Yl(e, t, n, r) {
	return e.tagName === "TEXTAREA" && (t === "width" || t === "height") && O(r) && n === r;
}
var Xl = "http://www.w3.org/1999/xlink";
function Zl(e, t, n, r, i, a = Ee(t)) {
	r && t.startsWith("xlink:") ? n == null ? e.removeAttributeNS(Xl, t.slice(6, t.length)) : e.setAttributeNS(Xl, t, n) : n == null || a && !Oe(n) ? e.removeAttribute(t) : e.setAttribute(t, a ? "" : k(n) ? String(n) : n);
}
function Ql(e, t, n, r, i) {
	if (t === "innerHTML" || t === "textContent") {
		n != null && (e[t] = t === "innerHTML" ? ol(n) : n);
		return;
	}
	let a = e.tagName;
	if (t === "value" && a !== "PROGRESS" && !a.includes("-")) {
		let r = a === "OPTION" ? e.getAttribute("value") || "" : e.value, i = n == null ? e.type === "checkbox" ? "on" : "" : String(n);
		(r !== i || !("_value" in e)) && (e.value = i), n ?? e.removeAttribute(t), e._value = n;
		return;
	}
	let o = !1;
	if (n === "" || n == null) {
		let r = typeof e[t];
		r === "boolean" ? n = Oe(n) : n == null && r === "string" ? (n = "", o = !0) : r === "number" && (n = 0, o = !0);
	}
	try {
		e[t] = n;
	} catch {}
	o && e.removeAttribute(i || t);
}
function $l(e, t, n, r) {
	e.addEventListener(t, n, r);
}
function eu(e, t, n, r) {
	e.removeEventListener(t, n, r);
}
var tu = /* @__PURE__ */ Symbol("_vei");
function nu(e, t, n, r, i = null) {
	let a = e[tu] || (e[tu] = {}), o = a[t];
	if (r && o) o.value = r;
	else {
		let [n, s] = au(t);
		r ? $l(e, n, a[t] = lu(r, i), s) : o && (eu(e, n, o, s), a[t] = void 0);
	}
}
var ru = /(Once|Passive|Capture)$/, iu = /^on:?(?:Once|Passive|Capture)$/;
function au(e) {
	let t, n;
	for (; (n = e.match(ru)) && !iu.test(e);) t || (t = {}), e = e.slice(0, e.length - n[1].length), t[n[1].toLowerCase()] = !0;
	return [e[2] === ":" ? e.slice(3) : N(e.slice(2)), t];
}
var ou = 0, su = /* @__PURE__ */ Promise.resolve(), cu = () => ou || (su.then(() => ou = 0), ou = Date.now());
function lu(e, t) {
	let n = (e) => {
		if (!e._vts) e._vts = Date.now();
		else if (e._vts <= n.attached) return;
		let r = n.value;
		if (S(r)) {
			let n = e.stopImmediatePropagation;
			e.stopImmediatePropagation = () => {
				n.call(e), e._stopped = !0;
			};
			let i = r.slice(), a = [e];
			for (let n = 0; n < i.length && !e._stopped; n++) {
				let e = i[n];
				e && cr(e, t, 5, a);
			}
		} else cr(r, t, 5, [e]);
	};
	return n.value = e, n.attached = cu(), n;
}
var uu = (e) => e.charCodeAt(0) === 111 && e.charCodeAt(1) === 110 && e.charCodeAt(2) > 96 && e.charCodeAt(2) < 123, du = (e, t, n, r, i, a) => {
	let o = i === "svg";
	t === "class" ? Ml(e, r, o) : t === "style" ? Ul(e, n, r) : g(t) ? _(t) || nu(e, t, n, r, a) : (t[0] === "." ? (t = t.slice(1), 1) : t[0] === "^" ? (t = t.slice(1), 0) : fu(e, t, r, o)) ? (Ql(e, t, r), !e.tagName.includes("-") && (t === "value" || t === "checked" || t === "selected") && Zl(e, t, r, o, a, t !== "value")) : e._isVueCE && (pu(e, t) || e._def.__asyncLoader && (/[A-Z]/.test(t) || !O(r))) ? Ql(e, M(t), r, a, t) : (t === "true-value" ? e._trueValue = r : t === "false-value" && (e._falseValue = r), Zl(e, t, r, o));
};
function fu(e, t, n, r) {
	if (r) return !!(t === "innerHTML" || t === "textContent" || t in e && uu(t) && D(n));
	if (t === "spellcheck" || t === "draggable" || t === "translate" || t === "autocorrect" || t === "sandbox" && e.tagName === "IFRAME" || t === "form" || t === "list" && e.tagName === "INPUT" || t === "type" && e.tagName === "TEXTAREA") return !1;
	if (t === "width" || t === "height") {
		let t = e.tagName;
		if (t === "IMG" || t === "VIDEO" || t === "CANVAS" || t === "SOURCE") return !1;
	}
	return uu(t) && O(n) ? !1 : t in e;
}
function pu(e, t) {
	let n = e._def.props;
	if (!n) return !1;
	let r = M(t);
	return Array.isArray(n) ? n.some((e) => M(e) === r) : Object.keys(n).some((e) => M(e) === r);
}
var mu = {};
// @__NO_SIDE_EFFECTS__
function hu(e, t, n) {
	let r = /* @__PURE__ */ Fi(e, t);
	j(r) && (r = v({}, r, t));
	class i extends vu {
		constructor(e) {
			super(r, e, n);
		}
	}
	return i.def = r, i;
}
var gu = /* @__NO_SIDE_EFFECTS__ */ ((e, t) => /* @__PURE__ */ hu(e, t, ud)), _u = typeof HTMLElement < "u" ? HTMLElement : class {}, vu = class e extends _u {
	constructor(e, t = {}, n = ld) {
		super(), this._def = e, this._props = t, this._createApp = n, this._isVueCE = !0, this._instance = null, this._app = null, this._nonce = this._def.nonce, this._connected = !1, this._resolved = !1, this._patching = !1, this._dirty = !1, this._numberProps = null, this._styleChildren = /* @__PURE__ */ new WeakSet(), this._styleAnchors = /* @__PURE__ */ new WeakMap(), this._ob = null, this.shadowRoot && n !== ld ? this._root = this.shadowRoot : e.shadowRoot === !1 ? this._root = this : (this.attachShadow(v({}, e.shadowRootOptions, { mode: "open" })), this._root = this.shadowRoot);
	}
	connectedCallback() {
		if (!this.isConnected) return;
		!this.shadowRoot && !this._resolved && this._parseSlots(), this._connected = !0;
		let t = this;
		for (; t = t && (t.assignedSlot || t.parentNode || t.host);) if (t instanceof e) {
			this._parent = t;
			break;
		}
		this._instance || (this._resolved ? this._mount(this._def) : t && t._pendingResolve ? this._pendingResolve = t._pendingResolve.then(() => {
			if (this._pendingResolve = void 0, this.isConnected) return this._resolveDef();
		}) : this._resolveDef());
	}
	_setParent(e = this._parent) {
		e && (this._instance.parent = e._instance, this._inheritParentContext(e));
	}
	_inheritParentContext(e = this._parent) {
		e && this._app && Object.setPrototypeOf(this._app._context.provides, e._instance.provides);
	}
	disconnectedCallback() {
		this._connected = !1, vr(() => {
			this._connected || (this._ob && (this._ob.disconnect(), this._ob = null), this._app && this._app.unmount(), this._instance && (this._instance.ce = void 0), this._app = this._instance = null, this._teleportTargets && (this._teleportTargets.clear(), this._teleportTargets = void 0));
		});
	}
	_processMutations(e) {
		for (let t of e) this._setAttr(t.attributeName);
	}
	_resolveDef() {
		if (this._pendingResolve) return this._pendingResolve;
		for (let e = 0; e < this.attributes.length; e++) this._setAttr(this.attributes[e].name);
		this._ob = new MutationObserver(this._processMutations.bind(this)), this._ob.observe(this, { attributes: !0 });
		let e = (e, t = !1) => {
			this._resolved = !0, this._pendingResolve = void 0;
			let { props: n, styles: r } = e, i;
			if (n && !S(n)) for (let e in n) {
				let t = n[e];
				(t === Number || t && t.type === Number) && (e in this._props && (this._props[e] = me(this._props[e])), (i || (i = /* @__PURE__ */ Object.create(null)))[M(e)] = !0);
			}
			this._numberProps = i, this._resolveProps(e), this.shadowRoot && this._applyStyles(r), this._mount(e);
		}, t = this._def.__asyncLoader;
		if (t) return this._pendingResolve = t().then((t) => {
			t.configureApp = this._def.configureApp, e(this._def = t, !0);
		}), this._pendingResolve;
		e(this._def);
	}
	_mount(e) {
		__VUE_PROD_DEVTOOLS__ && !e.name && (e.name = "VueElement"), this._app = this._createApp(e), this._inheritParentContext(), e.configureApp && e.configureApp(this._app), this._app._ceVNode = this._createVNode(), this._app.mount(this._root);
		let t = this._instance && this._instance.exposed;
		if (t) for (let e in t) x(this, e) || Object.defineProperty(this, e, { get: () => En(t[e]) });
	}
	_resolveProps(e) {
		let { props: t } = e, n = S(t) ? t : Object.keys(t || {});
		for (let e of Object.keys(this)) e[0] !== "_" && n.includes(e) && this._setProp(e, this[e]);
		for (let e of n.map(M)) Object.defineProperty(this, e, {
			get() {
				return this._getProp(e);
			},
			set(t) {
				this._setProp(e, t, !0, !this._patching);
			}
		});
	}
	_setAttr(e) {
		if (e.startsWith("data-v-")) return;
		let t = this.hasAttribute(e), n = t ? this.getAttribute(e) : mu, r = M(e);
		t && this._numberProps && this._numberProps[r] && (n = me(n)), this._setProp(r, n, !1, !0);
	}
	_getProp(e) {
		return this._props[e];
	}
	_setProp(e, t, n = !0, r = !1) {
		if (t !== this._props[e] && (this._dirty = !0, t === mu ? delete this._props[e] : (this._props[e] = t, e === "key" && this._app && (this._app._ceVNode.key = t)), r && this._instance && this._update(), n)) {
			let n = this._ob;
			n && (this._processMutations(n.takeRecords()), n.disconnect()), t === !0 ? this.setAttribute(N(e), "") : typeof t == "string" || typeof t == "number" ? this.setAttribute(N(e), t + "") : t || this.removeAttribute(N(e)), n && n.observe(this, { attributes: !0 });
		}
	}
	_update() {
		let e = this._createVNode();
		this._app && (e.appContext = this._app._context), sd(e, this._root);
	}
	_createVNode() {
		let e = {};
		this.shadowRoot || (e.onVnodeMounted = e.onVnodeUpdated = this._renderSlots.bind(this));
		let t = W(this._def, v(e, this._props));
		return this._instance || (t.ce = (e) => {
			this._instance = e, e.ce = this, e.isCE = !0;
			let t = (e, t) => {
				this.dispatchEvent(new CustomEvent(e, j(t[0]) ? v({ detail: t }, t[0]) : { detail: t }));
			};
			e.emit = (e, ...n) => {
				t(e, n), N(e) !== e && t(N(e), n);
			}, this._setParent();
		}), t;
	}
	_applyStyles(e, t, n) {
		if (!e) return;
		if (t) {
			if (t === this._def || this._styleChildren.has(t)) return;
			this._styleChildren.add(t);
		}
		let r = this._nonce, i = this.shadowRoot, a = n ? this._getStyleAnchor(n) || this._getStyleAnchor(this._def) : this._getRootStyleInsertionAnchor(i), o = null;
		for (let s = e.length - 1; s >= 0; s--) {
			let c = document.createElement("style");
			r && c.setAttribute("nonce", r), c.textContent = e[s], i.insertBefore(c, o || a), o = c, s === 0 && (n || this._styleAnchors.set(this._def, c), t && this._styleAnchors.set(t, c));
		}
	}
	_getStyleAnchor(e) {
		if (!e) return null;
		let t = this._styleAnchors.get(e);
		return t && t.parentNode === this.shadowRoot ? t : (t && this._styleAnchors.delete(e), null);
	}
	_getRootStyleInsertionAnchor(e) {
		for (let t = 0; t < e.childNodes.length; t++) {
			let n = e.childNodes[t];
			if (!(n instanceof HTMLStyleElement)) return n;
		}
		return null;
	}
	_parseSlots() {
		let e = this._slots = {}, t;
		for (; t = this.firstChild;) {
			let n = t.nodeType === 1 && t.getAttribute("slot") || "default";
			(e[n] || (e[n] = [])).push(t), this.removeChild(t);
		}
	}
	_renderSlots() {
		let e = this._getSlots(), t = this._instance.type.__scopeId;
		for (let n = 0; n < e.length; n++) {
			let r = e[n], i = r.getAttribute("name") || "default", a = this._slots[i], o = r.parentNode;
			if (a) for (let e of a) {
				if (t && e.nodeType === 1) {
					let n = t + "-s", r = document.createTreeWalker(e, 1);
					e.setAttribute(n, "");
					let i;
					for (; i = r.nextNode();) i.setAttribute(n, "");
				}
				o.insertBefore(e, r);
			}
			else for (; r.firstChild;) o.insertBefore(r.firstChild, r);
			o.removeChild(r);
		}
	}
	_getSlots() {
		let e = [this];
		this._teleportTargets && e.push(...this._teleportTargets);
		let t = /* @__PURE__ */ new Set();
		for (let n of e) {
			let e = n.querySelectorAll("slot");
			for (let n = 0; n < e.length; n++) t.add(e[n]);
		}
		return Array.from(t);
	}
	_injectChildStyle(e, t) {
		this._applyStyles(e.styles, e, t);
	}
	_beginPatch() {
		this._patching = !0, this._dirty = !1;
	}
	_endPatch() {
		this._patching = !1, this._dirty && this._instance && this._update();
	}
	_hasShadowRoot() {
		return this._def.shadowRoot !== !1;
	}
	_removeChildStyle(e) {}
};
function yu(e) {
	let t = wc();
	return t && t.ce || null;
}
function bu() {
	let e = yu();
	return e && e.shadowRoot;
}
function xu(e = "$style") {
	{
		let t = wc();
		if (!t) return f;
		let n = t.type.__cssModules;
		return n && n[e] || f;
	}
}
var Su = /* @__PURE__ */ new WeakMap(), Cu = /* @__PURE__ */ new WeakMap(), wu = /* @__PURE__ */ Symbol("_moveCb"), Tu = /* @__PURE__ */ Symbol("_enterCb"), Eu = /* @__PURE__ */ ((e) => (delete e.props.mode, e))({
	name: "TransitionGroup",
	props: /* @__PURE__ */ v({}, gl, {
		tag: String,
		moveClass: String
	}),
	setup(e, { slots: t }) {
		let n = wc(), r = Si(), i, a;
		return La(() => {
			if (!i.length) return;
			let t = e.moveClass || `${e.name || "v"}-move`;
			if (!ju(i[0].el, n.vnode.el, t)) {
				i = [];
				return;
			}
			i.forEach(Du), i.forEach(Ou);
			let r = i.filter(ku);
			jl(n.vnode.el), r.forEach((e) => {
				let n = e.el, r = n.style;
				Cl(n, t), r.transform = r.webkitTransform = r.transitionDuration = "";
				let i = n[wu] = (e) => {
					e && e.target !== n || (!e || e.propertyName.endsWith("transform")) && (n.removeEventListener("transitionend", i), n[wu] = null, wl(n, t));
				};
				n.addEventListener("transitionend", i);
			}), i = [];
		}), () => {
			let o = /* @__PURE__ */ R(e), s = bl(o), c = o.tag || H;
			if (i = [], a) for (let e = 0; e < a.length; e++) {
				let t = a[e];
				t.el && t.el instanceof Element && !t.el[Pl] && (i.push(t), Ni(t, Ai(t, s, r, n)), Su.set(t, Au(t.el)));
			}
			a = t.default ? Pi(t.default()) : [];
			for (let e = 0; e < a.length; e++) {
				let t = a[e];
				t.key != null && Ni(t, Ai(t, s, r, n));
			}
			return W(c, null, a);
		};
	}
});
function Du(e) {
	let t = e.el;
	t[wu] && t[wu](), t[Tu] && t[Tu]();
}
function Ou(e) {
	Cu.set(e, Au(e.el));
}
function ku(e) {
	let t = Su.get(e), n = Cu.get(e), r = t.left - n.left, i = t.top - n.top;
	if (r || i) {
		let t = e.el, n = t.style, a = t.getBoundingClientRect(), o = 1, s = 1;
		return t.offsetWidth && (o = a.width / t.offsetWidth), t.offsetHeight && (s = a.height / t.offsetHeight), (!Number.isFinite(o) || o === 0) && (o = 1), (!Number.isFinite(s) || s === 0) && (s = 1), Math.abs(o - 1) < .01 && (o = 1), Math.abs(s - 1) < .01 && (s = 1), n.transform = n.webkitTransform = `translate(${r / o}px,${i / s}px)`, n.transitionDuration = "0s", e;
	}
}
function Au(e) {
	let t = e.getBoundingClientRect();
	return {
		left: t.left,
		top: t.top
	};
}
function ju(e, t, n) {
	let r = e.cloneNode(), i = e[ml];
	i && i.forEach((e) => {
		e.split(/\s+/).forEach((e) => e && r.classList.remove(e));
	}), n.split(/\s+/).forEach((e) => e && r.classList.add(e)), r.style.display = "none";
	let a = t.nodeType === 1 ? t : t.parentNode;
	a.appendChild(r);
	let { hasTransform: o } = Ol(r);
	return a.removeChild(r), o;
}
var Mu = (e) => {
	let t = e.props["onUpdate:modelValue"] || !1;
	return S(t) ? (e) => de(t, e) : t;
};
function Nu(e) {
	e.target.composing = !0;
}
function Pu(e) {
	let t = e.target;
	t.composing && (t.composing = !1, t.dispatchEvent(new Event("input")));
}
var Fu = /* @__PURE__ */ Symbol("_assign"), Iu = /* @__PURE__ */ Symbol("_initialValue");
function Lu(e, t, n) {
	return t && (e = e.trim()), n && (e = pe(e)), e;
}
var Ru = {
	created(e, { modifiers: { lazy: t, trim: n, number: r } }, i) {
		e.parentNode && (e.type === "text" ? e[Iu] = e.defaultValue.replace(/[\r\n]/g, "") : e.type === "textarea" && (e[Iu] = e.defaultValue.replace(/\r\n?/g, "\n"))), e[Fu] = Mu(i);
		let a = r || i.props && i.props.type === "number";
		$l(e, t ? "change" : "input", (t) => {
			t.target.composing || e[Fu](Lu(e.value, n, a));
		}), (n || a) && $l(e, "change", () => {
			e.value = Lu(e.value, n, a);
		}), t || ($l(e, "compositionstart", Nu), $l(e, "compositionend", Pu), $l(e, "change", Pu));
	},
	mounted(e, { value: t, modifiers: { trim: n, number: r } }) {
		let i = t ?? "", a = e[Iu];
		delete e[Iu], a !== void 0 && (e.type === "text" || e.type === "textarea") && e.value !== a ? e[Fu](Lu(e.value, n, r)) : e.value = i;
	},
	beforeUpdate(e, { value: t, oldValue: n, modifiers: { lazy: r, trim: i, number: a } }, o) {
		if (e[Fu] = Mu(o), e.composing) return;
		let s = (a || e.type === "number") && !/^0\d/.test(e.value) ? pe(e.value) : e.value, c = t ?? "";
		if (s === c) return;
		let l = e.getRootNode();
		(l instanceof Document || l instanceof ShadowRoot) && l.activeElement === e && e.type !== "range" && (r && t === n || i && e.value.trim() === c) || (e.value = c);
	}
}, zu = {
	deep: !0,
	created(e, t, n) {
		e[Fu] = Mu(n), $l(e, "change", () => {
			let t = e._modelValue, n = Gu(e), r = e.checked, i = e[Fu];
			if (S(t)) {
				let e = ze(t, n), a = e !== -1;
				if (r && !a) i(t.concat(n));
				else if (!r && a) {
					let n = [...t];
					n.splice(e, 1), i(n);
				}
			} else if (w(t)) {
				let e = new Set(t);
				r ? e.add(n) : e.delete(n), i(e);
			} else i(Ku(e, r));
		});
	},
	mounted: Bu,
	beforeUpdate(e, t, n) {
		e[Fu] = Mu(n), Bu(e, t, n);
	}
};
function Bu(e, { value: t, oldValue: n }, r) {
	e._modelValue = t;
	let i;
	if (S(t)) i = ze(t, r.props.value) > -1;
	else if (w(t)) i = t.has(r.props.value);
	else {
		if (t === n) return;
		i = Re(t, Ku(e, !0));
	}
	e.checked !== i && (e.checked = i);
}
var Vu = {
	created(e, { value: t }, n) {
		e.checked = Re(t, n.props.value), e[Fu] = Mu(n), $l(e, "change", () => {
			e[Fu](Gu(e));
		});
	},
	beforeUpdate(e, { value: t, oldValue: n }, r) {
		e[Fu] = Mu(r), t !== n && (e.checked = Re(t, r.props.value));
	}
}, Hu = {
	deep: !0,
	created(e, { value: t, modifiers: { number: n } }, r) {
		e._modelValue = t, $l(e, "change", () => {
			let t = Array.prototype.filter.call(e.options, (e) => e.selected).map((e) => n ? pe(Gu(e)) : Gu(e)), r = e.multiple, i = r ? w(e._modelValue) ? new Set(t) : t : t[0], a = e._pendingValue = [r, r ? S(i) ? t.slice() : t : i];
			try {
				e[Fu](i);
			} finally {
				vr(() => {
					e._pendingValue === a && (e._pendingValue = void 0);
				});
			}
		}), e[Fu] = Mu(r);
	},
	mounted(e, { value: t }) {
		Wu(e, t);
	},
	beforeUpdate(e, { value: t }, n) {
		e._modelValue = t, e[Fu] = Mu(n);
	},
	updated(e, { value: t }) {
		let n = e._pendingValue;
		e._pendingValue = void 0, (!n || n[0] !== e.multiple || !Uu(t, n[1], n[0])) && Wu(e, t);
	}
};
function Uu(e, t, n) {
	if (!n || S(e)) return Re(e, t);
	if (w(e)) {
		if (e.size !== t.length) return !1;
		for (let n of t) if (!e.has(n)) return !1;
		return !0;
	}
	return !1;
}
function Wu(e, t) {
	let n = e.multiple, r = S(t);
	if (!n || r || w(t)) {
		for (let i = 0, a = e.options.length; i < a; i++) {
			let a = e.options[i], o = Gu(a);
			if (n) {
				if (r) {
					let e = typeof o;
					a.selected = e === "string" || e === "number" ? t.some((e) => String(e) === String(o)) : ze(t, o) > -1;
				} else a.selected = t.has(o);
			} else if (Re(Gu(a), t)) {
				e.selectedIndex !== i && (e.selectedIndex = i);
				return;
			}
		}
		!n && e.selectedIndex !== -1 && (e.selectedIndex = -1);
	}
}
function Gu(e) {
	return "_value" in e ? e._value : e.value;
}
function Ku(e, t) {
	let n = t ? "_trueValue" : "_falseValue";
	return n in e ? e[n] : t;
}
var qu = {
	created(e, t, n) {
		Yu(e, t, n, null, "created");
	},
	mounted(e, t, n) {
		Yu(e, t, n, null, "mounted");
	},
	beforeUpdate(e, t, n, r) {
		Yu(e, t, n, r, "beforeUpdate");
	},
	updated(e, t, n, r) {
		Yu(e, t, n, r, "updated");
	}
};
function Ju(e, t) {
	switch (e) {
		case "SELECT": return Hu;
		case "TEXTAREA": return Ru;
		default: switch (t) {
			case "checkbox": return zu;
			case "radio": return Vu;
			default: return Ru;
		}
	}
}
function Yu(e, t, n, r, i) {
	let a = Ju(e.tagName, n.props && n.props.type)[i];
	a && a(e, t, n, r);
}
function Xu() {
	Ru.getSSRProps = ({ value: e }) => ({ value: e }), Vu.getSSRProps = ({ value: e }, t) => {
		if (t.props && Re(t.props.value, e)) return { checked: !0 };
	}, zu.getSSRProps = ({ value: e }, t) => {
		if (S(e)) {
			if (t.props && ze(e, t.props.value) > -1) return { checked: !0 };
		} else if (w(e)) {
			if (t.props && e.has(t.props.value)) return { checked: !0 };
		} else if (e) return { checked: !0 };
	}, qu.getSSRProps = (e, t) => {
		if (typeof t.type != "string") return;
		let n = Ju(t.type.toUpperCase(), t.props && t.props.type);
		if (n.getSSRProps) return n.getSSRProps(e, t);
	};
}
var Zu = [
	"ctrl",
	"shift",
	"alt",
	"meta"
], Qu = {
	stop: (e) => e.stopPropagation(),
	prevent: (e) => e.preventDefault(),
	self: (e) => e.target !== e.currentTarget,
	ctrl: (e) => !e.ctrlKey,
	shift: (e) => !e.shiftKey,
	alt: (e) => !e.altKey,
	meta: (e) => !e.metaKey,
	left: (e) => "button" in e && e.button !== 0,
	middle: (e) => "button" in e && e.button !== 1,
	right: (e) => "button" in e && e.button !== 2,
	exact: (e, t) => Zu.some((n) => e[`${n}Key`] && !t.includes(n))
}, $u = (e, t) => {
	if (!e) return e;
	let n = e._withMods || (e._withMods = {}), r = t.join(".");
	return n[r] || (n[r] = ((n, ...r) => {
		for (let e = 0; e < t.length; e++) {
			let r = Qu[t[e]];
			if (r && r(n, t)) return;
		}
		return e(n, ...r);
	}));
}, ed = {
	esc: "escape",
	space: " ",
	up: "arrow-up",
	left: "arrow-left",
	right: "arrow-right",
	down: "arrow-down",
	delete: "backspace"
}, td = (e, t) => {
	let n = e._withKeys || (e._withKeys = {}), r = t.join(".");
	return n[r] || (n[r] = ((n) => {
		if (!("key" in n)) return;
		let r = N(n.key);
		if (t.some((e) => e === r || ed[e] === r)) return e(n);
	}));
}, nd = /* @__PURE__ */ v({ patchProp: du }, dl), rd, id = !1;
function ad() {
	return rd || (rd = Ss(nd));
}
function od() {
	return rd = id ? rd : Cs(nd), id = !0, rd;
}
var sd = ((...e) => {
	ad().render(...e);
}), cd = ((...e) => {
	od().hydrate(...e);
}), ld = ((...e) => {
	let t = ad().createApp(...e), { mount: n } = t;
	return t.mount = (e) => {
		let r = fd(e);
		if (!r) return;
		let i = t._component;
		!D(i) && !i.render && !i.template && (i.template = r.innerHTML), r.nodeType === 1 && (r.textContent = "");
		let a = n(r, !1, dd(r));
		return r instanceof Element && (r.removeAttribute("v-cloak"), r.setAttribute("data-v-app", "")), a;
	}, t;
}), ud = ((...e) => {
	let t = od().createApp(...e), { mount: n } = t;
	return t.mount = (e) => {
		let t = fd(e);
		if (t) return n(t, !0, dd(t));
	}, t;
});
function dd(e) {
	if (e instanceof SVGElement) return "svg";
	if (typeof MathMLElement == "function" && e instanceof MathMLElement) return "mathml";
}
function fd(e) {
	return O(e) ? document.querySelector(e) : e;
}
var pd = !1, md = () => {
	pd || (pd = !0, Xu(), Ll());
}, hd = /* @__PURE__ */ c({
	BaseTransition: () => Oi,
	BaseTransitionPropsValidators: () => wi,
	Comment: () => U,
	DeprecationTypes: () => null,
	EffectScope: () => Ge,
	ErrorCodes: () => ar,
	ErrorTypeStrings: () => el,
	Fragment: () => H,
	KeepAlive: () => wa,
	ReactiveEffect: () => Xe,
	Static: () => qs,
	Suspense: () => Fs,
	Teleport: () => _i,
	Text: () => Ks,
	TrackOpTypes: () => zn,
	Transition: () => _l,
	TransitionGroup: () => Eu,
	TriggerOpTypes: () => Bn,
	VueElement: () => vu,
	assertNumber: () => ir,
	callWithAsyncErrorHandling: () => cr,
	callWithErrorHandling: () => sr,
	camelize: () => M,
	capitalize: () => le,
	cloneVNode: () => dc,
	compatUtils: () => null,
	compile: () => gd,
	computed: () => qc,
	createApp: () => ld,
	createBlock: () => nc,
	createCommentVNode: () => mc,
	createElementBlock: () => tc,
	createElementVNode: () => cc,
	createHydrationRenderer: () => Cs,
	createPropsRestProxy: () => So,
	createRenderer: () => Ss,
	createSSRApp: () => ud,
	createSlots: () => $a,
	createStaticVNode: () => pc,
	createTextVNode: () => fc,
	createVNode: () => W,
	customRef: () => jn,
	defineAsyncComponent: () => xa,
	defineComponent: () => Fi,
	defineCustomElement: () => hu,
	defineEmits: () => lo,
	defineExpose: () => uo,
	defineModel: () => mo,
	defineOptions: () => fo,
	defineProps: () => co,
	defineSSRCustomElement: () => gu,
	defineSlots: () => po,
	devtools: () => tl,
	effect: () => lt,
	effectScope: () => Ke,
	getCurrentInstance: () => wc,
	getCurrentScope: () => qe,
	getCurrentWatcher: () => Wn,
	getTransitionRawChildren: () => Pi,
	guardReactiveProps: () => uc,
	h: () => Jc,
	handleError: () => lr,
	hasInjectionContext: () => Xr,
	hydrate: () => cd,
	hydrateOnIdle: () => ma,
	hydrateOnInteraction: () => va,
	hydrateOnMediaQuery: () => _a,
	hydrateOnVisible: () => ga,
	initCustomFormatter: () => Yc,
	initDirectivesForSSR: () => md,
	inject: () => Yr,
	isMemoSame: () => Zc,
	isProxy: () => _n,
	isReactive: () => mn,
	isReadonly: () => hn,
	isRef: () => z,
	isRuntimeOnly: () => Lc,
	isShallow: () => gn,
	isVNode: () => rc,
	markRaw: () => vn,
	mergeDefaults: () => bo,
	mergeModels: () => xo,
	mergeProps: () => vc,
	nextTick: () => vr,
	nodeOps: () => dl,
	normalizeClass: () => Ce,
	normalizeProps: () => we,
	normalizeStyle: () => ve,
	onActivated: () => Ea,
	onBeforeMount: () => Pa,
	onBeforeUnmount: () => Ra,
	onBeforeUpdate: () => Ia,
	onDeactivated: () => Da,
	onErrorCaptured: () => Ua,
	onMounted: () => Fa,
	onRenderTracked: () => Ha,
	onRenderTriggered: () => Va,
	onScopeDispose: () => Je,
	onServerPrefetch: () => Ba,
	onUnmounted: () => za,
	onUpdated: () => La,
	onWatcherCleanup: () => Gn,
	openBlock: () => Xs,
	patchProp: () => du,
	popScopeId: () => Ur,
	provide: () => Jr,
	proxyRefs: () => kn,
	pushScopeId: () => Hr,
	queuePostFlushCb: () => Sr,
	reactive: () => ln,
	readonly: () => dn,
	ref: () => xn,
	registerRuntimeCompiler: () => Ic,
	render: () => sd,
	renderList: () => Qa,
	renderSlot: () => eo,
	resolveComponent: () => Ka,
	resolveDirective: () => Ya,
	resolveDynamicComponent: () => Ja,
	resolveFilter: () => null,
	resolveTransitionHooks: () => Ai,
	setBlockTracking: () => $s,
	setDevtoolsHook: () => nl,
	setTransitionHooks: () => Ni,
	shallowReactive: () => un,
	shallowReadonly: () => fn,
	shallowRef: () => Sn,
	ssrContextKey: () => Zr,
	ssrUtils: () => rl,
	stop: () => ut,
	toDisplayString: () => Ve,
	toHandlerKey: () => ue,
	toHandlers: () => no,
	toRaw: () => R,
	toRef: () => Fn,
	toRefs: () => Mn,
	toValue: () => Dn,
	transformVNodeArgs: () => ac,
	triggerRef: () => Tn,
	unref: () => En,
	useAttrs: () => _o,
	useCssModule: () => xu,
	useCssVars: () => zl,
	useHost: () => yu,
	useId: () => Ii,
	useModel: () => Uo,
	useSSRContext: () => Qr,
	useShadowRoot: () => bu,
	useSlots: () => go,
	useTemplateRef: () => Ri,
	useTransitionState: () => Si,
	vModelCheckbox: () => zu,
	vModelDynamic: () => qu,
	vModelRadio: () => Vu,
	vModelSelect: () => Hu,
	vModelText: () => Ru,
	vShow: () => Fl,
	version: () => Qc,
	warn: () => $c,
	watch: () => ni,
	watchEffect: () => $r,
	watchPostEffect: () => ei,
	watchSyncEffect: () => ti,
	withAsyncContext: () => Co,
	withCtx: () => Gr,
	withDefaults: () => ho,
	withDirectives: () => Kr,
	withKeys: () => td,
	withMemo: () => Xc,
	withModifiers: () => $u,
	withScopeId: () => Wr
}), gd = () => {};
//#endregion
//#region node_modules/@intlify/shared/dist/shared.mjs
function _d(e, t) {
	typeof console < "u" && (console.warn("[intlify] " + e), t && console.warn(t.stack));
}
var vd = typeof window < "u", yd = (e, t = !1) => t ? Symbol.for(e) : Symbol(e), bd = (e, t, n) => xd({
	l: e,
	k: t,
	s: n
}), xd = (e) => JSON.stringify(e).replace(/\u2028/g, "\\u2028").replace(/\u2029/g, "\\u2029").replace(/\u0027/g, "\\u0027"), G = (e) => typeof e == "number" && isFinite(e), Sd = (e) => Id(e) === "[object Date]", Cd = (e) => Id(e) === "[object RegExp]", wd = (e) => Q(e) && Object.keys(e).length === 0, Td = Object.assign, Ed = Object.create, K = (e = null) => Ed(e), Dd, Od = () => Dd || (Dd = typeof globalThis < "u" ? globalThis : typeof self < "u" ? self : typeof window < "u" ? window : typeof global < "u" ? global : K());
function kd(e) {
	return e.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&apos;").replace(/\//g, "&#x2F;").replace(/=/g, "&#x3D;");
}
function Ad(e) {
	return e.replace(/&(?![a-zA-Z0-9#]{2,6};)/g, "&amp;").replace(/"/g, "&quot;").replace(/'/g, "&apos;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
function jd(e) {
	return e = e.replace(/(\w+)\s*=\s*"([^"]*)"/g, (e, t, n) => `${t}="${Ad(n)}"`), e = e.replace(/(\w+)\s*=\s*'([^']*)'/g, (e, t, n) => `${t}='${Ad(n)}'`), /\s*on\w+\s*=\s*["']?[^"'>]+["']?/gi.test(e) && (e = e.replace(/(\s+)(on)(\w+\s*=)/gi, "$1&#111;n$3")), [/(\s+(?:href|src|action|formaction)\s*=\s*["']?)\s*javascript:/gi, /(style\s*=\s*["'][^"']*url\s*\(\s*)javascript:/gi].forEach((t) => {
		e = e.replace(t, "$1javascript&#58;");
	}), e;
}
var Md = Object.prototype.hasOwnProperty;
function Nd(e, t) {
	return Md.call(e, t);
}
var q = Array.isArray, J = (e) => typeof e == "function", Y = (e) => typeof e == "string", X = (e) => typeof e == "boolean", Z = (e) => typeof e == "object" && !!e, Pd = (e) => Z(e) && J(e.then) && J(e.catch), Fd = Object.prototype.toString, Id = (e) => Fd.call(e), Q = (e) => Id(e) === "[object Object]", Ld = (e) => e == null ? "" : q(e) || Q(e) && e.toString === Fd ? JSON.stringify(e, null, 2) : String(e);
function Rd(e, t = "") {
	return e.reduce((e, n, r) => r === 0 ? e + n : e + t + n, "");
}
function zd() {
	let e = /* @__PURE__ */ new Map();
	return {
		events: e,
		on(t, n) {
			let r = e.get(t);
			r && r.push(n) || e.set(t, [n]);
		},
		off(t, n) {
			let r = e.get(t);
			r && r.splice(r.indexOf(n) >>> 0, 1);
		},
		emit(t, n) {
			(e.get(t) || []).slice().map((e) => e(n)), (e.get("*") || []).slice().map((e) => e(t, n));
		}
	};
}
var Bd = (e) => !Z(e) || q(e);
function Vd(e, t) {
	if (Bd(e) || Bd(t)) throw Error("Invalid value");
	let n = [{
		src: e,
		des: t
	}];
	for (; n.length;) {
		let { src: e, des: t } = n.pop();
		Object.keys(e).forEach((r) => {
			r !== "__proto__" && (Z(e[r]) && !Z(t[r]) && (t[r] = Array.isArray(e[r]) ? [] : K()), Bd(t[r]) || Bd(e[r]) ? t[r] = e[r] : n.push({
				src: e[r],
				des: t[r]
			}));
		});
	}
}
//#endregion
//#region node_modules/@intlify/message-compiler/dist/message-compiler.mjs
function Hd(e, t, n) {
	return {
		line: e,
		column: t,
		offset: n
	};
}
function Ud(e, t, n) {
	let r = {
		start: e,
		end: t
	};
	return n != null && (r.source = n), r;
}
var $ = {
	EXPECTED_TOKEN: 1,
	INVALID_TOKEN_IN_PLACEHOLDER: 2,
	UNTERMINATED_SINGLE_QUOTE_IN_PLACEHOLDER: 3,
	UNKNOWN_ESCAPE_SEQUENCE: 4,
	INVALID_UNICODE_ESCAPE_SEQUENCE: 5,
	UNBALANCED_CLOSING_BRACE: 6,
	UNTERMINATED_CLOSING_BRACE: 7,
	EMPTY_PLACEHOLDER: 8,
	NOT_ALLOW_NEST_PLACEHOLDER: 9,
	INVALID_LINKED_FORMAT: 10,
	MUST_HAVE_MESSAGES_IN_PLURAL: 11,
	UNEXPECTED_EMPTY_LINKED_MODIFIER: 12,
	UNEXPECTED_EMPTY_LINKED_KEY: 13,
	UNEXPECTED_LEXICAL_ANALYSIS: 14,
	UNHANDLED_CODEGEN_NODE_TYPE: 15,
	UNHANDLED_MINIFIER_NODE_TYPE: 16
};
$.EXPECTED_TOKEN, $.INVALID_TOKEN_IN_PLACEHOLDER, $.UNTERMINATED_SINGLE_QUOTE_IN_PLACEHOLDER, $.UNKNOWN_ESCAPE_SEQUENCE, $.INVALID_UNICODE_ESCAPE_SEQUENCE, $.UNBALANCED_CLOSING_BRACE, $.UNTERMINATED_CLOSING_BRACE, $.EMPTY_PLACEHOLDER, $.NOT_ALLOW_NEST_PLACEHOLDER, $.INVALID_LINKED_FORMAT, $.MUST_HAVE_MESSAGES_IN_PLURAL, $.UNEXPECTED_EMPTY_LINKED_MODIFIER, $.UNEXPECTED_EMPTY_LINKED_KEY, $.UNEXPECTED_LEXICAL_ANALYSIS, $.UNHANDLED_CODEGEN_NODE_TYPE, $.UNHANDLED_MINIFIER_NODE_TYPE;
function Wd(e, t, n = {}) {
	let { domain: r, messages: i, args: a } = n, o = SyntaxError(String(e));
	return o.code = e, t && (o.location = t), o.domain = r, o;
}
function Gd(e) {
	throw e;
}
var Kd = " ", qd = "\r", Jd = "\n", Yd = "\u2028", Xd = "\u2029";
function Zd(e) {
	let t = e, n = 0, r = 1, i = 1, a = 0, o = (e) => t[e] === qd && t[e + 1] === Jd, s = (e) => t[e] === Jd, c = (e) => t[e] === Xd, l = (e) => t[e] === Yd, u = (e) => o(e) || s(e) || c(e) || l(e), d = () => n, f = () => r, p = () => i, m = () => a, h = (e) => o(e) || c(e) || l(e) ? Jd : t[e], g = () => h(n), _ = () => h(n + a);
	function v() {
		return a = 0, u(n) && (r++, i = 0), o(n) && n++, n++, i++, t[n];
	}
	function y() {
		return o(n + a) && a++, a++, t[n + a];
	}
	function b() {
		n = 0, r = 1, i = 1, a = 0;
	}
	function x(e = 0) {
		a = e;
	}
	function S() {
		let e = n + a;
		for (; e !== n;) v();
		a = 0;
	}
	return {
		index: d,
		line: f,
		column: p,
		peekOffset: m,
		charAt: h,
		currentChar: g,
		currentPeek: _,
		next: v,
		peek: y,
		reset: b,
		resetPeek: x,
		skipToPeek: S
	};
}
var Qd = void 0, $d = "'", ef = "tokenizer";
function tf(e, t = {}) {
	let n = t.location !== !1, r = Zd(e), i = () => r.index(), a = () => Hd(r.line(), r.column(), r.index()), o = a(), s = i(), c = {
		currentType: 13,
		offset: s,
		startLoc: o,
		endLoc: o,
		lastType: 13,
		lastOffset: s,
		lastStartLoc: o,
		lastEndLoc: o,
		braceNest: 0,
		inLinked: !1,
		text: ""
	}, l = () => c, { onError: u } = t;
	function d(e, t, r, ...i) {
		let a = l();
		if (t.column += r, t.offset += r, u) {
			let r = Wd(e, n ? Ud(a.startLoc, t) : null, {
				domain: ef,
				args: i
			});
			u(r);
		}
	}
	function f(e, t, r) {
		e.endLoc = a(), e.currentType = t;
		let i = { type: t };
		return n && (i.loc = Ud(e.startLoc, e.endLoc)), r != null && (i.value = r), i;
	}
	let p = (e) => f(e, 13);
	function m(e, t) {
		return e.currentChar() === t ? (e.next(), t) : (d($.EXPECTED_TOKEN, a(), 0, t), "");
	}
	function h(e) {
		let t = "";
		for (; e.currentPeek() === Kd || e.currentPeek() === Jd;) t += e.currentPeek(), e.peek();
		return t;
	}
	function g(e) {
		let t = h(e);
		return e.skipToPeek(), t;
	}
	function _(e) {
		if (e === Qd) return !1;
		let t = e.charCodeAt(0);
		return t >= 97 && t <= 122 || t >= 65 && t <= 90 || t === 95;
	}
	function v(e) {
		if (e === Qd) return !1;
		let t = e.charCodeAt(0);
		return t >= 48 && t <= 57;
	}
	function y(e, t) {
		let { currentType: n } = t;
		if (n !== 2) return !1;
		h(e);
		let r = _(e.currentPeek());
		return e.resetPeek(), r;
	}
	function b(e, t) {
		let { currentType: n } = t;
		if (n !== 2) return !1;
		h(e);
		let r = v(e.currentPeek() === "-" ? e.peek() : e.currentPeek());
		return e.resetPeek(), r;
	}
	function x(e, t) {
		let { currentType: n } = t;
		if (n !== 2) return !1;
		h(e);
		let r = e.currentPeek() === $d;
		return e.resetPeek(), r;
	}
	function S(e, t) {
		let { currentType: n } = t;
		if (n !== 7) return !1;
		h(e);
		let r = e.currentPeek() === ".";
		return e.resetPeek(), r;
	}
	function C(e, t) {
		let { currentType: n } = t;
		if (n !== 8) return !1;
		h(e);
		let r = _(e.currentPeek());
		return e.resetPeek(), r;
	}
	function w(e, t) {
		let { currentType: n } = t;
		if (n !== 7 && n !== 11) return !1;
		h(e);
		let r = e.currentPeek() === ":";
		return e.resetPeek(), r;
	}
	function T(e, t) {
		let { currentType: n } = t;
		if (n !== 9) return !1;
		let r = () => {
			let t = e.currentPeek();
			return t === "{" ? _(e.peek()) : t === "@" || t === "|" || t === ":" || t === "." || t === Kd || !t ? !1 : t === Jd ? (e.peek(), r()) : D(e, !1);
		}, i = r();
		return e.resetPeek(), i;
	}
	function E(e) {
		h(e);
		let t = e.currentPeek() === "|";
		return e.resetPeek(), t;
	}
	function D(e, t = !0) {
		let n = (t = !1, r = "") => {
			let i = e.currentPeek();
			return i === "{" || i === "@" || !i ? t : i === "|" ? r !== Kd && r !== Jd : i === Kd ? (e.peek(), n(!0, Kd)) : i !== Jd || (e.peek(), n(!0, Jd));
		}, r = n();
		return t && e.resetPeek(), r;
	}
	function O(e, t) {
		let n = e.currentChar();
		if (n !== Qd) return t(n) ? (e.next(), n) : null;
	}
	function k(e) {
		let t = e.charCodeAt(0);
		return t >= 97 && t <= 122 || t >= 65 && t <= 90 || t >= 48 && t <= 57 || t === 95 || t === 36;
	}
	function A(e) {
		return O(e, k);
	}
	function ee(e) {
		let t = e.charCodeAt(0);
		return t >= 97 && t <= 122 || t >= 65 && t <= 90 || t >= 48 && t <= 57 || t === 95 || t === 36 || t === 45;
	}
	function te(e) {
		return O(e, ee);
	}
	function ne(e) {
		let t = e.charCodeAt(0);
		return t >= 48 && t <= 57;
	}
	function re(e) {
		return O(e, ne);
	}
	function j(e) {
		let t = e.charCodeAt(0);
		return t >= 48 && t <= 57 || t >= 65 && t <= 70 || t >= 97 && t <= 102;
	}
	function ie(e) {
		return O(e, j);
	}
	function ae(e) {
		let t = "", n = "";
		for (; t = re(e);) n += t;
		return n;
	}
	function oe(e) {
		let t = "";
		for (;;) {
			let n = e.currentChar();
			if (n === "\\") {
				let r = e.peek();
				r === "{" || r === "}" || r === "@" || r === "|" || r === "\\" ? (t += n + r, e.next(), e.next()) : (e.resetPeek(), t += n, e.next());
			} else if (n === "{" || n === "}" || n === "@" || n === "|" || !n) break;
			else if (n === Kd || n === Jd) {
				if (D(e)) t += n, e.next();
				else if (E(e)) break;
				else t += n, e.next();
			} else t += n, e.next();
		}
		return t;
	}
	function se(e) {
		g(e);
		let t = "", n = "";
		for (; t = te(e);) n += t;
		let r = e.currentChar();
		if (r && r !== "}" && r !== Qd && r !== Kd && r !== Jd && r !== "　") {
			let t = de(e);
			return d($.INVALID_TOKEN_IN_PLACEHOLDER, a(), 0, n + t), n + t;
		}
		return e.currentChar() === Qd && d($.UNTERMINATED_CLOSING_BRACE, a(), 0), n;
	}
	function M(e) {
		g(e);
		let t = "";
		return e.currentChar() === "-" ? (e.next(), t += `-${ae(e)}`) : t += ae(e), e.currentChar() === Qd && d($.UNTERMINATED_CLOSING_BRACE, a(), 0), t;
	}
	function ce(e) {
		return e !== $d && e !== Jd;
	}
	function N(e) {
		g(e), m(e, "'");
		let t = "", n = "";
		for (; t = O(e, ce);) n += t === "\\" ? le(e) : t;
		let r = e.currentChar();
		return r === Jd || r === Qd ? (d($.UNTERMINATED_SINGLE_QUOTE_IN_PLACEHOLDER, a(), 0), r === Jd && (e.next(), m(e, "'")), n) : (m(e, "'"), n);
	}
	function le(e) {
		let t = e.currentChar();
		switch (t) {
			case "\\":
			case "'": return e.next(), `\\${t}`;
			case "u": return ue(e, t, 4);
			case "U": return ue(e, t, 6);
			default: return d($.UNKNOWN_ESCAPE_SEQUENCE, a(), 0, t), "";
		}
	}
	function ue(e, t, n) {
		m(e, t);
		let r = "";
		for (let i = 0; i < n; i++) {
			let n = ie(e);
			if (!n) {
				d($.INVALID_UNICODE_ESCAPE_SEQUENCE, a(), 0, `\\${t}${r}${e.currentChar()}`);
				break;
			}
			r += n;
		}
		return `\\${t}${r}`;
	}
	function P(e) {
		return e !== "{" && e !== "}" && e !== Kd && e !== Jd;
	}
	function de(e) {
		g(e);
		let t = "", n = "";
		for (; t = O(e, P);) n += t;
		return n;
	}
	function fe(e) {
		let t = "", n = "";
		for (; t = A(e);) n += t;
		return n;
	}
	function pe(e) {
		let t = (n) => {
			let r = e.currentChar();
			return r === "{" || r === "@" || r === "|" || r === "(" || r === ")" || !r || r === Kd ? n : (n += r, e.next(), t(n));
		};
		return t("");
	}
	function me(e) {
		g(e);
		let t = m(e, "|");
		return g(e), t;
	}
	function he(e, t) {
		let n = null;
		switch (e.currentChar()) {
			case "{": return t.braceNest >= 1 && d($.NOT_ALLOW_NEST_PLACEHOLDER, a(), 0), e.next(), n = f(t, 2, "{"), g(e), t.braceNest++, n;
			case "}": return t.braceNest > 0 && t.currentType === 2 && d($.EMPTY_PLACEHOLDER, a(), 0), e.next(), n = f(t, 3, "}"), t.braceNest--, t.braceNest > 0 && g(e), t.inLinked && t.braceNest === 0 && (t.inLinked = !1), n;
			case "@": return t.braceNest > 0 && d($.UNTERMINATED_CLOSING_BRACE, a(), 0), n = ge(e, t) || p(t), t.braceNest = 0, n;
			default: {
				let r = !0, i = !0, o = !0;
				if (E(e)) return t.braceNest > 0 && d($.UNTERMINATED_CLOSING_BRACE, a(), 0), n = f(t, 1, me(e)), t.braceNest = 0, t.inLinked = !1, n;
				if (t.braceNest > 0 && (t.currentType === 4 || t.currentType === 5 || t.currentType === 6)) return d($.UNTERMINATED_CLOSING_BRACE, a(), 0), t.braceNest = 0, _e(e, t);
				if (r = y(e, t)) return n = f(t, 4, se(e)), g(e), n;
				if (i = b(e, t)) return n = f(t, 5, M(e)), g(e), n;
				if (o = x(e, t)) return n = f(t, 6, N(e)), g(e), n;
				if (!r && !i && !o) return n = f(t, 12, de(e)), d($.INVALID_TOKEN_IN_PLACEHOLDER, a(), 0, n.value), g(e), n;
				break;
			}
		}
		return n;
	}
	function ge(e, t) {
		let { currentType: n } = t, r = null, i = e.currentChar();
		switch ((n === 7 || n === 8 || n === 11 || n === 9) && (i === Jd || i === Kd) && d($.INVALID_LINKED_FORMAT, a(), 0), i) {
			case "@": return e.next(), r = f(t, 7, "@"), t.inLinked = !0, r;
			case ".": return g(e), e.next(), f(t, 8, ".");
			case ":": return g(e), e.next(), f(t, 9, ":");
			default: return E(e) ? (r = f(t, 1, me(e)), t.braceNest = 0, t.inLinked = !1, r) : S(e, t) || w(e, t) ? (g(e), ge(e, t)) : C(e, t) ? (g(e), f(t, 11, fe(e))) : T(e, t) ? (g(e), i === "{" ? he(e, t) || r : f(t, 10, pe(e))) : (n === 7 && d($.INVALID_LINKED_FORMAT, a(), 0), t.braceNest = 0, t.inLinked = !1, _e(e, t));
		}
	}
	function _e(e, t) {
		let n = { type: 13 };
		if (t.braceNest > 0) return he(e, t) || p(t);
		if (t.inLinked) return ge(e, t) || p(t);
		switch (e.currentChar()) {
			case "{": return he(e, t) || p(t);
			case "}": return d($.UNBALANCED_CLOSING_BRACE, a(), 0), e.next(), f(t, 3, "}");
			case "@": return ge(e, t) || p(t);
			default:
				if (E(e)) return n = f(t, 1, me(e)), t.braceNest = 0, t.inLinked = !1, n;
				if (D(e)) return f(t, 0, oe(e));
		}
		return n;
	}
	function ve() {
		let { currentType: e, offset: t, startLoc: n, endLoc: o } = c;
		return c.lastType = e, c.lastOffset = t, c.lastStartLoc = n, c.lastEndLoc = o, c.offset = i(), c.startLoc = a(), r.currentChar() === Qd ? f(c, 13) : _e(r, c);
	}
	return {
		nextToken: ve,
		currentOffset: i,
		currentPosition: a,
		context: l
	};
}
var nf = "parser", rf = /(?:\\\\|\\'|\\u([0-9a-fA-F]{4})|\\U([0-9a-fA-F]{6}))/g, af = /\\([\\@{}|])/g;
function of(e, t) {
	return t;
}
function sf(e, t, n) {
	switch (e) {
		case "\\\\": return "\\";
		case "\\'": return "'";
		default: {
			let e = parseInt(t || n, 16);
			return e <= 55295 || e >= 57344 ? String.fromCodePoint(e) : "�";
		}
	}
}
function cf(e = {}) {
	let t = e.location !== !1, { onError: n } = e;
	function r(e, r, i, a, ...o) {
		let s = e.currentPosition();
		if (s.offset += a, s.column += a, n) {
			let e = Wd(r, t ? Ud(i, s) : null, {
				domain: nf,
				args: o
			});
			n(e);
		}
	}
	function i(e, n, r) {
		let i = { type: e };
		return t && (i.start = n, i.end = n, i.loc = {
			start: r,
			end: r
		}), i;
	}
	function a(e, n, r, i) {
		t && (e.end = n, e.loc && (e.loc.end = r));
	}
	function o(e, t) {
		let n = e.context(), r = i(3, n.offset, n.startLoc);
		return r.value = t.replace(af, of), a(r, e.currentOffset(), e.currentPosition()), r;
	}
	function s(e, t) {
		let { lastOffset: n, lastStartLoc: r } = e.context(), o = i(5, n, r);
		return o.index = parseInt(t, 10), e.nextToken(), a(o, e.currentOffset(), e.currentPosition()), o;
	}
	function c(e, t) {
		let { lastOffset: n, lastStartLoc: r } = e.context(), o = i(4, n, r);
		return o.key = t, e.nextToken(), a(o, e.currentOffset(), e.currentPosition()), o;
	}
	function l(e, t) {
		let { lastOffset: n, lastStartLoc: r } = e.context(), o = i(9, n, r);
		return o.value = t.replace(rf, sf), e.nextToken(), a(o, e.currentOffset(), e.currentPosition()), o;
	}
	function u(e) {
		let t = e.nextToken(), n = e.context(), { lastOffset: o, lastStartLoc: s } = n, c = i(8, o, s);
		return t.type === 11 ? (t.value ?? r(e, $.UNEXPECTED_LEXICAL_ANALYSIS, n.lastStartLoc, 0, lf(t)), c.value = t.value || "", a(c, e.currentOffset(), e.currentPosition()), { node: c }) : (r(e, $.UNEXPECTED_EMPTY_LINKED_MODIFIER, n.lastStartLoc, 0), c.value = "", a(c, o, s), {
			nextConsumeToken: t,
			node: c
		});
	}
	function d(e, t) {
		let n = e.context(), r = i(7, n.offset, n.startLoc);
		return r.value = t, a(r, e.currentOffset(), e.currentPosition()), r;
	}
	function f(e) {
		let t = e.context(), n = i(6, t.offset, t.startLoc), o = e.nextToken();
		if (o.type === 8) {
			let t = u(e);
			n.modifier = t.node, o = t.nextConsumeToken || e.nextToken();
		}
		switch (o.type !== 9 && r(e, $.UNEXPECTED_LEXICAL_ANALYSIS, t.lastStartLoc, 0, lf(o)), o = e.nextToken(), o.type === 2 && (o = e.nextToken()), o.type) {
			case 10:
				o.value ?? r(e, $.UNEXPECTED_LEXICAL_ANALYSIS, t.lastStartLoc, 0, lf(o)), n.key = d(e, o.value || "");
				break;
			case 4:
				o.value ?? r(e, $.UNEXPECTED_LEXICAL_ANALYSIS, t.lastStartLoc, 0, lf(o)), n.key = c(e, o.value || "");
				break;
			case 5:
				o.value ?? r(e, $.UNEXPECTED_LEXICAL_ANALYSIS, t.lastStartLoc, 0, lf(o)), n.key = s(e, o.value || "");
				break;
			case 6:
				o.value ?? r(e, $.UNEXPECTED_LEXICAL_ANALYSIS, t.lastStartLoc, 0, lf(o)), n.key = l(e, o.value || "");
				break;
			default: {
				r(e, $.UNEXPECTED_EMPTY_LINKED_KEY, t.lastStartLoc, 0);
				let s = e.context(), c = i(7, s.offset, s.startLoc);
				return c.value = "", a(c, s.offset, s.startLoc), n.key = c, a(n, s.offset, s.startLoc), {
					nextConsumeToken: o,
					node: n
				};
			}
		}
		return a(n, e.currentOffset(), e.currentPosition()), { node: n };
	}
	function p(e) {
		let t = e.context(), n = i(2, t.currentType === 1 ? e.currentOffset() : t.offset, t.currentType === 1 ? t.endLoc : t.startLoc);
		n.items = [];
		let u = null;
		do {
			let i = u || e.nextToken();
			switch (u = null, i.type) {
				case 0:
					i.value ?? r(e, $.UNEXPECTED_LEXICAL_ANALYSIS, t.lastStartLoc, 0, lf(i)), n.items.push(o(e, i.value || ""));
					break;
				case 5:
					i.value ?? r(e, $.UNEXPECTED_LEXICAL_ANALYSIS, t.lastStartLoc, 0, lf(i)), n.items.push(s(e, i.value || ""));
					break;
				case 4:
					i.value ?? r(e, $.UNEXPECTED_LEXICAL_ANALYSIS, t.lastStartLoc, 0, lf(i)), n.items.push(c(e, i.value || ""));
					break;
				case 6:
					i.value ?? r(e, $.UNEXPECTED_LEXICAL_ANALYSIS, t.lastStartLoc, 0, lf(i)), n.items.push(l(e, i.value || ""));
					break;
				case 7: {
					let t = f(e);
					n.items.push(t.node), u = t.nextConsumeToken || null;
					break;
				}
			}
		} while (t.currentType !== 13 && t.currentType !== 1);
		return a(n, t.currentType === 1 ? t.lastOffset : e.currentOffset(), t.currentType === 1 ? t.lastEndLoc : e.currentPosition()), n;
	}
	function m(e, t, n, o) {
		let s = e.context(), c = o.items.length === 0, l = i(1, t, n);
		l.cases = [], l.cases.push(o);
		do {
			let t = p(e);
			c || (c = t.items.length === 0), l.cases.push(t);
		} while (s.currentType !== 13);
		return c && r(e, $.MUST_HAVE_MESSAGES_IN_PLURAL, n, 0), a(l, e.currentOffset(), e.currentPosition()), l;
	}
	function h(e) {
		let t = e.context(), { offset: n, startLoc: r } = t, i = p(e);
		return t.currentType === 13 ? i : m(e, n, r, i);
	}
	function g(n) {
		let o = tf(n, Td({}, e)), s = o.context(), c = i(0, s.offset, s.startLoc);
		return t && c.loc && (c.loc.source = n), c.body = h(o), e.onCacheKey && (c.cacheKey = e.onCacheKey(n)), s.currentType !== 13 && r(o, $.UNEXPECTED_LEXICAL_ANALYSIS, s.lastStartLoc, 0, n[s.offset] || ""), a(c, o.currentOffset(), o.currentPosition()), c;
	}
	return { parse: g };
}
function lf(e) {
	if (e.type === 13) return "EOF";
	let t = (e.value || "").replace(/\r?\n/gu, "\\n");
	return t.length > 10 ? t.slice(0, 9) + "…" : t;
}
function uf(e, t = {}) {
	let n = {
		ast: e,
		helpers: /* @__PURE__ */ new Set()
	};
	return {
		context: () => n,
		helper: (e) => (n.helpers.add(e), e)
	};
}
function df(e, t) {
	for (let n = 0; n < e.length; n++) ff(e[n], t);
}
function ff(e, t) {
	switch (e.type) {
		case 1:
			df(e.cases, t), t.helper("plural");
			break;
		case 2:
			df(e.items, t);
			break;
		case 6:
			ff(e.key, t), t.helper("linked"), t.helper("type");
			break;
		case 5:
			t.helper("interpolate"), t.helper("list");
			break;
		case 4: t.helper("interpolate"), t.helper("named");
	}
}
function pf(e, t = {}) {
	let n = uf(e);
	n.helper("normalize"), e.body && ff(e.body, n);
	let r = n.context();
	e.helpers = Array.from(r.helpers);
}
function mf(e) {
	let t = e.body;
	return t.type === 2 ? hf(t) : t.cases.forEach((e) => hf(e)), e;
}
function hf(e) {
	if (e.items.length === 1) {
		let t = e.items[0];
		(t.type === 3 || t.type === 9) && (e.static = t.value, delete t.value);
	} else {
		let t = [];
		for (let n = 0; n < e.items.length; n++) {
			let r = e.items[n];
			if (r.type !== 3 && r.type !== 9 || r.value == null) break;
			t.push(r.value);
		}
		if (t.length === e.items.length) {
			e.static = Rd(t);
			for (let t = 0; t < e.items.length; t++) {
				let n = e.items[t];
				(n.type === 3 || n.type === 9) && delete n.value;
			}
		}
	}
}
function gf(e) {
	switch (e.t = e.type, e.type) {
		case 0: {
			let t = e;
			gf(t.body), t.b = t.body, delete t.body;
			break;
		}
		case 1: {
			let t = e, n = t.cases;
			for (let e = 0; e < n.length; e++) gf(n[e]);
			t.c = n, delete t.cases;
			break;
		}
		case 2: {
			let t = e, n = t.items;
			for (let e = 0; e < n.length; e++) gf(n[e]);
			t.i = n, delete t.items, t.static && (t.s = t.static, delete t.static);
			break;
		}
		case 3:
		case 9:
		case 8:
		case 7: {
			let t = e;
			t.value && (t.v = t.value, delete t.value);
			break;
		}
		case 6: {
			let t = e;
			gf(t.key), t.k = t.key, delete t.key, t.modifier && (gf(t.modifier), t.m = t.modifier, delete t.modifier);
			break;
		}
		case 5: {
			let t = e;
			t.i = t.index, delete t.index;
			break;
		}
		case 4: {
			let t = e;
			t.k = t.key, delete t.key;
			break;
		}
	}
	delete e.type;
}
function _f(e, t) {
	let { sourceMap: n, filename: r, breakLineCode: i, needIndent: a } = t, o = t.location !== !1, s = {
		filename: r,
		code: "",
		column: 1,
		line: 1,
		offset: 0,
		map: void 0,
		breakLineCode: i,
		needIndent: a,
		indentLevel: 0
	};
	o && e.loc && (s.source = e.loc.source);
	let c = () => s;
	function l(e, t) {
		s.code += e;
	}
	function u(e, t = !0) {
		let n = t ? i : "";
		l(a ? n + "  ".repeat(e) : n);
	}
	function d(e = !0) {
		let t = ++s.indentLevel;
		e && u(t);
	}
	function f(e = !0) {
		let t = --s.indentLevel;
		e && u(t);
	}
	function p() {
		u(s.indentLevel);
	}
	return {
		context: c,
		push: l,
		indent: d,
		deindent: f,
		newline: p,
		helper: (e) => `_${e}`,
		needIndent: () => s.needIndent
	};
}
function vf(e, t) {
	let { helper: n } = e;
	e.push(`${n("linked")}(`), Sf(e, t.key), t.modifier ? (e.push(", "), Sf(e, t.modifier), e.push(", _type")) : e.push(", undefined, _type"), e.push(")");
}
function yf(e, t) {
	let { helper: n, needIndent: r } = e;
	e.push(`${n("normalize")}([`), e.indent(r());
	let i = t.items.length;
	for (let n = 0; n < i && (Sf(e, t.items[n]), n !== i - 1); n++) e.push(", ");
	e.deindent(r()), e.push("])");
}
function bf(e, t) {
	let { helper: n, needIndent: r } = e;
	if (t.cases.length > 1) {
		e.push(`${n("plural")}([`), e.indent(r());
		let i = t.cases.length;
		for (let n = 0; n < i && (Sf(e, t.cases[n]), n !== i - 1); n++) e.push(", ");
		e.deindent(r()), e.push("])");
	}
}
function xf(e, t) {
	t.body ? Sf(e, t.body) : e.push("null");
}
function Sf(e, t) {
	let { helper: n } = e;
	switch (t.type) {
		case 0:
			xf(e, t);
			break;
		case 1:
			bf(e, t);
			break;
		case 2:
			yf(e, t);
			break;
		case 6:
			vf(e, t);
			break;
		case 8:
			e.push(JSON.stringify(t.value), t);
			break;
		case 7:
			e.push(JSON.stringify(t.value), t);
			break;
		case 5:
			e.push(`${n("interpolate")}(${n("list")}(${t.index}))`, t);
			break;
		case 4:
			e.push(`${n("interpolate")}(${n("named")}(${JSON.stringify(t.key)}))`, t);
			break;
		case 9:
			e.push(JSON.stringify(t.value), t);
			break;
		case 3: e.push(JSON.stringify(t.value), t);
	}
}
var Cf = (e, t = {}) => {
	let n = Y(t.mode) ? t.mode : "normal", r = Y(t.filename) ? t.filename : "message.intl", i = !!t.sourceMap, a = t.breakLineCode == null ? n === "arrow" ? ";" : "\n" : t.breakLineCode, o = t.needIndent ? t.needIndent : n !== "arrow", s = e.helpers || [], c = _f(e, {
		mode: n,
		filename: r,
		sourceMap: i,
		breakLineCode: a,
		needIndent: o
	});
	c.push(n === "normal" ? "function __msg__ (ctx) {" : "(ctx) => {"), c.indent(o), s.length > 0 && (c.push(`const { ${Rd(s.map((e) => `${e}: _${e}`), ", ")} } = ctx`), c.newline()), c.push("return "), Sf(c, e), c.deindent(o), c.push("}"), delete e.helpers;
	let { code: l, map: u } = c.context();
	return {
		ast: e,
		code: l,
		map: u ? u.toJSON() : void 0
	};
};
function wf(e, t = {}) {
	let n = Td({}, t), r = !!n.jit, i = !!n.minify, a = n.optimize == null || n.optimize, o = cf(n).parse(e);
	return r ? (a && mf(o), i && gf(o), {
		ast: o,
		code: ""
	}) : (pf(o, n), Cf(o, n));
}
//#endregion
//#region node_modules/@intlify/core-base/dist/core-base.mjs
function Tf() {
	typeof __INTLIFY_DROP_MESSAGE_COMPILER__ != "boolean" && (Od().__INTLIFY_DROP_MESSAGE_COMPILER__ = !1);
}
function Ef(e) {
	return Z(e) && If(e) === 0 && (Nd(e, "b") || Nd(e, "body"));
}
var Df = ["b", "body"];
function Of(e) {
	return Uf(e, Df);
}
var kf = ["c", "cases"];
function Af(e) {
	return Uf(e, kf, []);
}
var jf = ["s", "static"];
function Mf(e) {
	return Uf(e, jf);
}
var Nf = ["i", "items"];
function Pf(e) {
	return Uf(e, Nf, []);
}
var Ff = ["t", "type"];
function If(e) {
	return Uf(e, Ff);
}
var Lf = ["v", "value"];
function Rf(e, t) {
	let n = Uf(e, Lf);
	if (n != null) return n;
	throw Gf(t);
}
var zf = ["m", "modifier"];
function Bf(e) {
	return Uf(e, zf);
}
var Vf = ["k", "key"];
function Hf(e) {
	let t = Uf(e, Vf);
	if (t) return t;
	throw Gf(6);
}
function Uf(e, t, n) {
	for (let n = 0; n < t.length; n++) {
		let r = t[n];
		if (Nd(e, r) && e[r] != null) return e[r];
	}
	return n;
}
var Wf = [
	...Df,
	...kf,
	...jf,
	...Nf,
	...Vf,
	...zf,
	...Lf,
	...Ff
];
function Gf(e) {
	return /* @__PURE__ */ Error(`unhandled node type: ${e}`);
}
function Kf(e) {
	return (t) => qf(t, e);
}
function qf(e, t) {
	let n = Of(t);
	if (n == null) throw Gf(0);
	if (If(n) === 1) {
		let t = Af(n);
		return e.plural(t.reduce((t, n) => [...t, Jf(e, n)], []));
	}
	return Jf(e, n);
}
function Jf(e, t) {
	let n = Mf(t);
	if (n != null) return e.type === "text" ? n : e.normalize([n]);
	{
		let n = Pf(t).reduce((t, n) => [...t, Yf(e, n)], []);
		return e.normalize(n);
	}
}
function Yf(e, t) {
	let n = If(t);
	switch (n) {
		case 3: return Rf(t, n);
		case 9: return Rf(t, n);
		case 4: {
			let r = t;
			if (Nd(r, "k") && r.k) return e.interpolate(e.named(r.k));
			if (Nd(r, "key") && r.key) return e.interpolate(e.named(r.key));
			throw Gf(n);
		}
		case 5: {
			let r = t;
			if (Nd(r, "i") && G(r.i)) return e.interpolate(e.list(r.i));
			if (Nd(r, "index") && G(r.index)) return e.interpolate(e.list(r.index));
			throw Gf(n);
		}
		case 6: {
			let n = t, r = Bf(n), i = Hf(n);
			return e.linked(Yf(e, i), r ? Yf(e, r) : void 0, e.type);
		}
		case 7: return Rf(t, n);
		case 8: return Rf(t, n);
		default: throw Error(`unhandled node on format message part: ${n}`);
	}
}
var Xf = (e) => e, Zf = K();
function Qf(e, t = {}) {
	let n = !1, r = t.onError || Gd;
	return t.onError = (e) => {
		n = !0, r(e);
	}, {
		...wf(e, t),
		detectError: n
	};
}
/* #__NO_SIDE_EFFECTS__ */
function $f(e, t) {
	if (!__INTLIFY_DROP_MESSAGE_COMPILER__ && Y(e)) {
		X(t.warnHtmlMessage) && t.warnHtmlMessage;
		let n = (t.onCacheKey || Xf)(e), r = Zf[n];
		if (r) return r;
		let { ast: i, detectError: a } = Qf(e, {
			...t,
			location: !1,
			jit: !0
		}), o = Kf(i);
		return a ? o : Zf[n] = o;
	}
	{
		let t = e.cacheKey;
		return t ? Zf[t] || (Zf[t] = Kf(e)) : Kf(e);
	}
}
var ep = {
	INVALID_ARGUMENT: 17,
	INVALID_DATE_ARGUMENT: 18,
	INVALID_ISO_DATE_ARGUMENT: 19,
	NOT_SUPPORT_NON_STRING_MESSAGE: 20,
	NOT_SUPPORT_LOCALE_PROMISE_VALUE: 21,
	NOT_SUPPORT_LOCALE_ASYNC_FUNCTION: 22,
	NOT_SUPPORT_LOCALE_TYPE: 23
};
function tp(e) {
	return Wd(e, null, void 0);
}
ep.INVALID_ARGUMENT, ep.INVALID_DATE_ARGUMENT, ep.INVALID_ISO_DATE_ARGUMENT, ep.NOT_SUPPORT_NON_STRING_MESSAGE, ep.NOT_SUPPORT_LOCALE_PROMISE_VALUE, ep.NOT_SUPPORT_LOCALE_ASYNC_FUNCTION, ep.NOT_SUPPORT_LOCALE_TYPE;
function np(e, t) {
	return t.locale == null ? ip(e.locale) : ip(t.locale);
}
var rp;
function ip(e) {
	if (Y(e)) return e;
	if (J(e)) {
		if (e.resolvedOnce && rp != null) return rp;
		if (e.constructor.name === "Function") {
			let t = e();
			if (Pd(t)) throw tp(ep.NOT_SUPPORT_LOCALE_PROMISE_VALUE);
			return rp = t;
		}
		throw tp(ep.NOT_SUPPORT_LOCALE_ASYNC_FUNCTION);
	}
	throw tp(ep.NOT_SUPPORT_LOCALE_TYPE);
}
function ap(e, t, n) {
	return [.../* @__PURE__ */ new Set([n, ...q(t) ? t : Z(t) ? Object.keys(t) : Y(t) ? [t] : [n]])];
}
function op(e, t, n) {
	let r = Y(n) ? n : Sp, i = e;
	i.__localeChainCache || (i.__localeChainCache = /* @__PURE__ */ new Map());
	let a = i.__localeChainCache.get(r);
	if (!a) {
		a = [];
		let e = [n];
		for (; q(e);) e = sp(a, e, t);
		let o = q(t) || !Q(t) ? t : t.default ? t.default : null;
		e = Y(o) ? [o] : o, q(e) && sp(a, e, !1), i.__localeChainCache.set(r, a);
	}
	return a;
}
function sp(e, t, n) {
	let r = !0;
	for (let i = 0; i < t.length && X(r); i++) {
		let a = t[i];
		Y(a) && (r = cp(e, t[i], n));
	}
	return r;
}
function cp(e, t, n) {
	let r, i = t.split("-");
	do
		r = lp(e, i.join("-"), n), i.splice(-1, 1);
	while (i.length && r === !0);
	return r;
}
function lp(e, t, n) {
	let r = !1;
	if (!e.includes(t) && (r = !0, t)) {
		r = t[t.length - 1] !== "!";
		let i = t.replace(/!/g, "");
		e.push(i), (q(n) || Q(n)) && n[i] && (r = n[i]);
	}
	return r;
}
var up = [];
up[0] = {
	w: [0],
	i: [3, 0],
	"[": [4],
	o: [7]
}, up[1] = {
	w: [1],
	".": [2],
	"[": [4],
	o: [7]
}, up[2] = {
	w: [2],
	i: [3, 0],
	0: [3, 0]
}, up[3] = {
	i: [3, 0],
	0: [3, 0],
	w: [1, 1],
	".": [2, 1],
	"[": [4, 1],
	o: [7, 1]
}, up[4] = {
	"'": [5, 0],
	"\"": [6, 0],
	"[": [4, 2],
	"]": [1, 3],
	o: 8,
	l: [4, 0]
}, up[5] = {
	"'": [4, 0],
	o: 8,
	l: [5, 0]
}, up[6] = {
	"\"": [4, 0],
	o: 8,
	l: [6, 0]
};
var dp = /^\s?(?:true|false|-?[\d.]+|'[^']*'|"[^"]*")\s?$/;
function fp(e) {
	return dp.test(e);
}
function pp(e) {
	let t = e.charCodeAt(0);
	return t === e.charCodeAt(e.length - 1) && (t === 34 || t === 39) ? e.slice(1, -1) : e;
}
function mp(e) {
	if (e == null) return "o";
	switch (e.charCodeAt(0)) {
		case 91:
		case 93:
		case 46:
		case 34:
		case 39: return e;
		case 95:
		case 36:
		case 45: return "i";
		case 9:
		case 10:
		case 13:
		case 160:
		case 65279:
		case 8232:
		case 8233: return "w";
	}
	return "i";
}
function hp(e) {
	let t = e.trim();
	return e.charAt(0) === "0" && isNaN(parseInt(e)) ? !1 : fp(t) ? pp(t) : "*" + t;
}
function gp(e) {
	let t = [], n = -1, r = 0, i = 0, a, o, s, c, l, u, d, f = [];
	f[0] = () => {
		o === void 0 ? o = s : o += s;
	}, f[1] = () => {
		o !== void 0 && (t.push(o), o = void 0);
	}, f[2] = () => {
		f[0](), i++;
	}, f[3] = () => {
		if (i > 0) i--, r = 4, f[0]();
		else {
			if (i = 0, o === void 0 || (o = hp(o), o === !1)) return !1;
			f[1]();
		}
	};
	function p() {
		let t = e[n + 1];
		if (r === 5 && t === "'" || r === 6 && t === "\"") return n++, s = "\\" + t, f[0](), !0;
	}
	for (; r !== null;) if (n++, a = e[n], !(a === "\\" && p())) {
		if (c = mp(a), d = up[r], l = d[c] || d.l || 8, l === 8 || (r = l[0], l[1] !== void 0 && (u = f[l[1]], u && (s = a, u() === !1)))) return;
		if (r === 7) return t;
	}
}
var _p = /* @__PURE__ */ new Map();
function vp(e, t) {
	return Z(e) ? e[t] : null;
}
function yp(e, t) {
	if (!Z(e)) return null;
	let n = _p.get(t);
	if (n || (n = gp(t), n && _p.set(t, n)), !n) return null;
	let r = n.length, i = e, a = 0;
	for (; a < r;) {
		let e = n[a];
		if (Wf.includes(e) && Ef(i) || !Z(i) || !Nd(i, e)) return null;
		let t = i[e];
		if (t === void 0 || J(i)) return null;
		i = t, a++;
	}
	return i;
}
var bp = {
	NOT_FOUND_KEY: 1,
	FALLBACK_TO_TRANSLATE: 2,
	CANNOT_FORMAT_NUMBER: 3,
	FALLBACK_TO_NUMBER_FORMAT: 4,
	CANNOT_FORMAT_DATE: 5,
	FALLBACK_TO_DATE_FORMAT: 6,
	EXPERIMENTAL_CUSTOM_MESSAGE_COMPILER: 7,
	INVALID_NUMBER_ARGUMENT: 8,
	INVALID_DATE_ARGUMENT: 9
};
bp.NOT_FOUND_KEY, bp.FALLBACK_TO_TRANSLATE, bp.CANNOT_FORMAT_NUMBER, bp.FALLBACK_TO_NUMBER_FORMAT, bp.CANNOT_FORMAT_DATE, bp.FALLBACK_TO_DATE_FORMAT, bp.EXPERIMENTAL_CUSTOM_MESSAGE_COMPILER, bp.INVALID_NUMBER_ARGUMENT, bp.INVALID_DATE_ARGUMENT;
var xp = "11.3.2", Sp = "en-US", Cp = (e) => `${e.charAt(0).toLocaleUpperCase()}${e.substr(1)}`;
function wp() {
	return {
		upper: (e, t) => t === "text" && Y(e) ? e.toUpperCase() : t === "vnode" && Z(e) && "__v_isVNode" in e ? e.children.toUpperCase() : e,
		lower: (e, t) => t === "text" && Y(e) ? e.toLowerCase() : t === "vnode" && Z(e) && "__v_isVNode" in e ? e.children.toLowerCase() : e,
		capitalize: (e, t) => t === "text" && Y(e) ? Cp(e) : t === "vnode" && Z(e) && "__v_isVNode" in e ? Cp(e.children) : e
	};
}
var Tp;
function Ep(e) {
	Tp = e;
}
var Dp;
function Op(e) {
	Dp = e;
}
var kp;
function Ap(e) {
	kp = e;
}
var jp = null, Mp = (e) => {
	jp = e;
}, Np = () => jp, Pp = 0;
function Fp(e = {}) {
	let t = J(e.onWarn) ? e.onWarn : _d, n = Y(e.version) ? e.version : xp, r = Y(e.locale) || J(e.locale) ? e.locale : Sp, i = J(r) ? Sp : r, a = q(e.fallbackLocale) || Q(e.fallbackLocale) || Y(e.fallbackLocale) || e.fallbackLocale === !1 ? e.fallbackLocale : i, o = Q(e.messages) ? e.messages : Ip(i), s = Q(e.datetimeFormats) ? e.datetimeFormats : Ip(i), c = Q(e.numberFormats) ? e.numberFormats : Ip(i), l = Td(K(), e.modifiers, wp()), u = e.pluralRules || K(), d = J(e.missing) ? e.missing : null, f = X(e.missingWarn) || Cd(e.missingWarn) ? e.missingWarn : !0, p = X(e.fallbackWarn) || Cd(e.fallbackWarn) ? e.fallbackWarn : !0, m = !!e.fallbackFormat, h = !!e.unresolving, g = J(e.postTranslation) ? e.postTranslation : null, _ = Q(e.processor) ? e.processor : null, v = !X(e.warnHtmlMessage) || e.warnHtmlMessage, y = !!e.escapeParameter, b = J(e.messageCompiler) ? e.messageCompiler : Tp, x = J(e.messageResolver) ? e.messageResolver : Dp || vp, S = J(e.localeFallbacker) ? e.localeFallbacker : kp || ap, C = Z(e.fallbackContext) ? e.fallbackContext : void 0, w = e, T = Z(w.__datetimeFormatters) ? w.__datetimeFormatters : /* @__PURE__ */ new Map(), E = Z(w.__numberFormatters) ? w.__numberFormatters : /* @__PURE__ */ new Map(), D = Z(w.__meta) ? w.__meta : {};
	Pp++;
	let O = {
		version: n,
		cid: Pp,
		locale: r,
		fallbackLocale: a,
		messages: o,
		modifiers: l,
		pluralRules: u,
		missing: d,
		missingWarn: f,
		fallbackWarn: p,
		fallbackFormat: m,
		unresolving: h,
		postTranslation: g,
		processor: _,
		warnHtmlMessage: v,
		escapeParameter: y,
		messageCompiler: b,
		messageResolver: x,
		localeFallbacker: S,
		fallbackContext: C,
		onWarn: t,
		__meta: D
	};
	return O.datetimeFormats = s, O.numberFormats = c, O.__datetimeFormatters = T, O.__numberFormatters = E, O;
}
var Ip = (e) => ({ [e]: K() });
function Lp(e, t, n, r, i) {
	let { missing: a, onWarn: o } = e;
	if (a !== null) {
		let r = a(e, n, t, i);
		return Y(r) ? r : t;
	}
	return t;
}
function Rp(e, t, n) {
	let r = e;
	r.__localeChainCache = /* @__PURE__ */ new Map(), e.localeFallbacker(e, n, t);
}
function zp(e, t) {
	return e !== t && e.split("-")[0] === t.split("-")[0];
}
function Bp(e, t) {
	let n = t.indexOf(e);
	if (n === -1) return !1;
	for (let r = n + 1; r < t.length; r++) if (zp(e, t[r])) return !0;
	return !1;
}
var Vp = typeof Intl < "u";
Vp && Intl.DateTimeFormat, Vp && Intl.NumberFormat;
function Hp(e, ...t) {
	let { datetimeFormats: n, unresolving: r, fallbackLocale: i, onWarn: a, localeFallbacker: o } = e, { __datetimeFormatters: s } = e;
	if (!Y(t[0]) && !Sd(t[0]) && !G(t[0])) return "";
	let [c, l, u, d] = Wp(...t), f = X(u.missingWarn) ? u.missingWarn : e.missingWarn;
	X(u.fallbackWarn) ? u.fallbackWarn : e.fallbackWarn;
	let p = !!u.part, m = np(e, u), h = o(e, i, m);
	if (!Y(c) || c === "") return new Intl.DateTimeFormat(m.replace(/!/g, ""), d).format(l);
	let g = {}, _, v = null;
	for (let t = 0; t < h.length && (_ = h[t], g = n[_] || {}, v = g[c], !Q(v)); t++) Lp(e, c, _, f, "datetime format");
	if (!Q(v) || !Y(_)) return r ? -1 : c;
	let y = `${_}__${c}`;
	wd(d) || (y = `${y}__${JSON.stringify(d)}`);
	let b = s.get(y);
	return b || (b = new Intl.DateTimeFormat(_, Td({}, v, d)), s.set(y, b)), p ? b.formatToParts(l) : b.format(l);
}
var Up = [
	"localeMatcher",
	"weekday",
	"era",
	"year",
	"month",
	"day",
	"hour",
	"minute",
	"second",
	"timeZoneName",
	"formatMatcher",
	"hour12",
	"timeZone",
	"dateStyle",
	"timeStyle",
	"calendar",
	"dayPeriod",
	"numberingSystem",
	"hourCycle",
	"fractionalSecondDigits"
];
function Wp(...e) {
	let [t, n, r, i] = e, a = K(), o = K(), s;
	if (Y(t)) {
		let e = t.match(/(\d{4}-\d{2}-\d{2})(T|\s)?(.*)/);
		if (!e) throw tp(ep.INVALID_ISO_DATE_ARGUMENT);
		let n = e[3] ? e[3].trim().startsWith("T") ? `${e[1].trim()}${e[3].trim()}` : `${e[1].trim()}T${e[3].trim()}` : e[1].trim();
		s = new Date(n);
		try {
			s.toISOString();
		} catch {
			throw tp(ep.INVALID_ISO_DATE_ARGUMENT);
		}
	} else if (Sd(t)) {
		if (isNaN(t.getTime())) throw tp(ep.INVALID_DATE_ARGUMENT);
		s = t;
	} else if (G(t)) s = t;
	else throw tp(ep.INVALID_ARGUMENT);
	return Y(n) ? a.key = n : Q(n) && Object.keys(n).forEach((e) => {
		Up.includes(e) ? o[e] = n[e] : a[e] = n[e];
	}), Y(r) ? a.locale = r : Q(r) && (o = r), Q(i) && (o = i), [
		a.key || "",
		s,
		a,
		o
	];
}
function Gp(e, t, n) {
	let r = e;
	for (let e in n) {
		let n = `${t}__${e}`;
		r.__datetimeFormatters.has(n) && r.__datetimeFormatters.delete(n);
	}
}
function Kp(e, ...t) {
	let { numberFormats: n, unresolving: r, fallbackLocale: i, onWarn: a, localeFallbacker: o } = e, { __numberFormatters: s } = e;
	if (!G(t[0])) return "";
	let [c, l, u, d] = Jp(...t), f = X(u.missingWarn) ? u.missingWarn : e.missingWarn;
	X(u.fallbackWarn) ? u.fallbackWarn : e.fallbackWarn;
	let p = !!u.part, m = np(e, u), h = o(e, i, m);
	if (!Y(c) || c === "") return new Intl.NumberFormat(m.replace(/!/g, ""), d).format(l);
	let g = {}, _, v = null;
	for (let t = 0; t < h.length && (_ = h[t], g = n[_] || {}, v = g[c], !Q(v)); t++) Lp(e, c, _, f, "number format");
	if (!Q(v) || !Y(_)) return r ? -1 : c;
	let y = `${_}__${c}`;
	wd(d) || (y = `${y}__${JSON.stringify(d)}`);
	let b = s.get(y);
	return b || (b = new Intl.NumberFormat(_, Td({}, v, d)), s.set(y, b)), p ? b.formatToParts(l) : b.format(l);
}
var qp = [
	"localeMatcher",
	"style",
	"currency",
	"currencyDisplay",
	"currencySign",
	"useGrouping",
	"minimumIntegerDigits",
	"minimumFractionDigits",
	"maximumFractionDigits",
	"minimumSignificantDigits",
	"maximumSignificantDigits",
	"compactDisplay",
	"notation",
	"signDisplay",
	"unit",
	"unitDisplay",
	"roundingMode",
	"roundingPriority",
	"roundingIncrement",
	"trailingZeroDisplay"
];
function Jp(...e) {
	let [t, n, r, i] = e, a = K(), o = K();
	if (!G(t)) throw tp(ep.INVALID_ARGUMENT);
	let s = t;
	return Y(n) ? a.key = n : Q(n) && Object.keys(n).forEach((e) => {
		qp.includes(e) ? o[e] = n[e] : a[e] = n[e];
	}), Y(r) ? a.locale = r : Q(r) && (o = r), Q(i) && (o = i), [
		a.key || "",
		s,
		a,
		o
	];
}
function Yp(e, t, n) {
	let r = e;
	for (let e in n) {
		let n = `${t}__${e}`;
		r.__numberFormatters.has(n) && r.__numberFormatters.delete(n);
	}
}
var Xp = (e) => e, Zp = (e) => "", Qp = "text", $p = (e) => e.length === 0 ? "" : Rd(e), em = Ld;
function tm(e, t) {
	return e = Math.abs(e), t === 2 ? e === 1 ? 0 : 1 : Math.min(e, 2);
}
function nm(e) {
	let t = G(e.pluralIndex) ? e.pluralIndex : -1;
	return G(e.named?.count) ? e.named.count : G(e.named?.n) ? e.named.n : t;
}
function rm(e = {}) {
	let t = e.locale, n = nm(e), r = Y(t) && J(e.pluralRules?.[t]) ? e.pluralRules[t] : tm, i = r === tm ? void 0 : tm, a = (e) => e[r(n, e.length, i)], o = e.list || [], s = (e) => o[e], c = e.named || K();
	G(e.pluralIndex) && (c.count || (c.count = e.pluralIndex), c.n || (c.n = e.pluralIndex));
	let l = (e) => c[e];
	function u(t, n) {
		return (J(e.messages) ? e.messages(t, !!n) : Z(e.messages) ? e.messages[t] : !1) || (e.parent ? e.parent.message(t) : Zp);
	}
	let d = (t) => e.modifiers ? e.modifiers[t] : Xp, f = J(e.processor?.normalize) ? e.processor.normalize : $p, p = J(e.processor?.interpolate) ? e.processor.interpolate : em, m = {
		list: s,
		named: l,
		plural: a,
		linked: (e, ...t) => {
			let [n, r] = t, i = "text", a = "";
			t.length === 1 ? Z(n) ? (a = n.modifier || a, i = n.type || i) : Y(n) && (a = n || a) : t.length === 2 && (Y(n) && (a = n || a), Y(r) && (i = r || i));
			let o = u(e, !0)(m), s = o === "" || o === void 0 ? e : o, c = i === "vnode" && q(s) && a ? s[0] : s;
			return a ? d(a)(c, i) : c;
		},
		message: u,
		type: Y(e.processor?.type) ? e.processor.type : Qp,
		interpolate: p,
		normalize: f,
		values: Td(K(), o, c)
	};
	return m;
}
var im = () => "", am = (e) => J(e);
function om(e, ...t) {
	let { fallbackFormat: n, postTranslation: r, unresolving: i, messageCompiler: a, fallbackLocale: o, messages: s } = e, [c, l] = dm(...t), u = X(l.missingWarn) ? l.missingWarn : e.missingWarn, d = X(l.fallbackWarn) ? l.fallbackWarn : e.fallbackWarn, f = X(l.escapeParameter) ? l.escapeParameter : e.escapeParameter, p = !!l.resolvedMessage, m = Y(l.default) || X(l.default) ? X(l.default) ? a ? c : () => c : l.default : n ? a ? c : () => c : null, h = n || m != null && (Y(m) || J(m)), g = np(e, l);
	f && sm(l);
	let [_, v, y] = p ? [
		c,
		g,
		s[g] || K()
	] : cm(e, c, g, o, d, u), b = _, x = c;
	if (!p && !(Y(b) || Ef(b) || am(b)) && h && (b = m, x = b), !p && (!(Y(b) || Ef(b) || am(b)) || !Y(v))) return i ? -1 : c;
	let S = !1, C = am(b) ? b : lm(e, c, v, b, x, () => {
		S = !0;
	});
	if (S) return b;
	let w = um(e, C, rm(pm(e, v, y, l))), T = r ? r(w, c) : w;
	return f && Y(T) && (T = jd(T)), T;
}
function sm(e) {
	q(e.list) ? e.list = e.list.map((e) => Y(e) ? kd(e) : e) : Z(e.named) && Object.keys(e.named).forEach((t) => {
		Y(e.named[t]) && (e.named[t] = kd(e.named[t]));
	});
}
function cm(e, t, n, r, i, a) {
	let { messages: o, onWarn: s, messageResolver: c, localeFallbacker: l } = e, u = l(e, r, n), d = K(), f, p = null;
	for (let n = 0; n < u.length && (f = u[n], d = o[f] || K(), (p = c(d, t)) === null && (p = d[t]), !(Y(p) || Ef(p) || am(p))); n++) if (!Bp(f, u)) {
		let n = Lp(e, t, f, a, "translate");
		n !== t && (p = n);
	}
	return [
		p,
		f,
		d
	];
}
function lm(e, t, n, r, i, a) {
	let { messageCompiler: o, warnHtmlMessage: s } = e;
	if (am(r)) {
		let e = r;
		return e.locale = e.locale || n, e.key = e.key || t, e;
	}
	if (o == null) {
		let e = (() => r);
		return e.locale = n, e.key = t, e;
	}
	let c = o(r, fm(e, n, i, r, s, a));
	return c.locale = n, c.key = t, c.source = r, c;
}
function um(e, t, n) {
	return t(n);
}
function dm(...e) {
	let [t, n, r] = e, i = K();
	if (!Y(t) && !G(t) && !am(t) && !Ef(t)) throw tp(ep.INVALID_ARGUMENT);
	let a = G(t) ? String(t) : (am(t), t);
	return G(n) ? i.plural = n : Y(n) ? i.default = n : Q(n) && !wd(n) ? i.named = n : q(n) && (i.list = n), G(r) ? i.plural = r : Y(r) ? i.default = r : Q(r) && Td(i, r), [a, i];
}
function fm(e, t, n, r, i, a) {
	return {
		locale: t,
		key: n,
		warnHtmlMessage: i,
		onError: (e) => {
			throw a && a(e), e;
		},
		onCacheKey: (e) => bd(t, n, e)
	};
}
function pm(e, t, n, r) {
	let { modifiers: i, pluralRules: a, messageResolver: o, fallbackLocale: s, fallbackWarn: c, missingWarn: l, fallbackContext: u } = e, d = {
		locale: t,
		modifiers: i,
		pluralRules: a,
		messages: (r, i) => {
			let a = o(n, r);
			if (a == null && (u || i)) {
				let [n, , i] = cm(u || e, r, t, s, c, l);
				a = n ?? o(i, r);
			}
			if (Y(a) || Ef(a)) {
				let n = !1, i = lm(e, r, t, a, r, () => {
					n = !0;
				});
				return n ? im : i;
			}
			return am(a) ? a : im;
		}
	};
	return e.processor && (d.processor = e.processor), r.list && (d.list = r.list), r.named && (d.named = r.named), G(r.plural) && (d.pluralIndex = r.plural), d;
}
Tf();
//#endregion
//#region node_modules/vue-i18n/node_modules/@vue/devtools-api/lib/esm/env.js
function mm() {
	return hm().__VUE_DEVTOOLS_GLOBAL_HOOK__;
}
function hm() {
	return typeof navigator < "u" && typeof window < "u" ? window : typeof globalThis < "u" ? globalThis : {};
}
var gm = typeof Proxy == "function", _m = "devtools-plugin:setup", vm = "plugin:settings:set", ym, bm;
function xm() {
	return ym === void 0 && (typeof window < "u" && window.performance ? (ym = !0, bm = window.performance) : typeof globalThis < "u" && globalThis.perf_hooks?.performance ? (ym = !0, bm = globalThis.perf_hooks.performance) : ym = !1), ym;
}
function Sm() {
	return xm() ? bm.now() : Date.now();
}
//#endregion
//#region node_modules/vue-i18n/node_modules/@vue/devtools-api/lib/esm/proxy.js
var Cm = class {
	constructor(e, t) {
		this.target = null, this.targetQueue = [], this.onQueue = [], this.plugin = e, this.hook = t;
		let n = {};
		if (e.settings) for (let t in e.settings) n[t] = e.settings[t].defaultValue;
		let r = `__vue-devtools-plugin-settings__${e.id}`, i = Object.assign({}, n);
		try {
			let e = localStorage.getItem(r), t = JSON.parse(e);
			Object.assign(i, t);
		} catch {}
		this.fallbacks = {
			getSettings() {
				return i;
			},
			setSettings(e) {
				try {
					localStorage.setItem(r, JSON.stringify(e));
				} catch {}
				i = e;
			},
			now() {
				return Sm();
			}
		}, t && t.on(vm, (e, t) => {
			e === this.plugin.id && this.fallbacks.setSettings(t);
		}), this.proxiedOn = new Proxy({}, { get: (e, t) => this.target ? this.target.on[t] : (...e) => {
			this.onQueue.push({
				method: t,
				args: e
			});
		} }), this.proxiedTarget = new Proxy({}, { get: (e, t) => this.target ? this.target[t] : t === "on" ? this.proxiedOn : Object.keys(this.fallbacks).includes(t) ? (...e) => (this.targetQueue.push({
			method: t,
			args: e,
			resolve: () => {}
		}), this.fallbacks[t](...e)) : (...e) => new Promise((n) => {
			this.targetQueue.push({
				method: t,
				args: e,
				resolve: n
			});
		}) });
	}
	async setRealTarget(e) {
		this.target = e;
		for (let e of this.onQueue) this.target.on[e.method](...e.args);
		for (let e of this.targetQueue) e.resolve(await this.target[e.method](...e.args));
	}
};
//#endregion
//#region node_modules/vue-i18n/node_modules/@vue/devtools-api/lib/esm/index.js
function wm(e, t) {
	let n = e, r = hm(), i = mm(), a = gm && n.enableEarlyProxy;
	if (i && (r.__VUE_DEVTOOLS_PLUGIN_API_AVAILABLE__ || !a)) i.emit(_m, e, t);
	else {
		let e = a ? new Cm(n, i) : null;
		(r.__VUE_DEVTOOLS_PLUGINS__ = r.__VUE_DEVTOOLS_PLUGINS__ || []).push({
			pluginDescriptor: n,
			setupFn: t,
			proxy: e
		}), e && t(e.proxiedTarget);
	}
}
//#endregion
//#region node_modules/vue-i18n/dist/vue-i18n.mjs
var Tm = "11.3.2";
function Em() {
	typeof __INTLIFY_DROP_MESSAGE_COMPILER__ != "boolean" && (Od().__INTLIFY_DROP_MESSAGE_COMPILER__ = !1);
}
var Dm = {
	UNEXPECTED_RETURN_TYPE: 24,
	INVALID_ARGUMENT: 25,
	MUST_BE_CALL_SETUP_TOP: 26,
	NOT_INSTALLED: 27,
	REQUIRED_VALUE: 28,
	INVALID_VALUE: 29,
	CANNOT_SETUP_VUE_DEVTOOLS_PLUGIN: 30,
	NOT_INSTALLED_WITH_PROVIDE: 31,
	UNEXPECTED_ERROR: 32,
	NOT_COMPATIBLE_LEGACY_VUE_I18N: 33,
	NOT_AVAILABLE_COMPOSITION_IN_LEGACY: 34
};
function Om(e, ...t) {
	return Wd(e, null, void 0);
}
Dm.UNEXPECTED_RETURN_TYPE, Dm.INVALID_ARGUMENT, Dm.MUST_BE_CALL_SETUP_TOP, Dm.NOT_INSTALLED, Dm.UNEXPECTED_ERROR, Dm.REQUIRED_VALUE, Dm.INVALID_VALUE, Dm.CANNOT_SETUP_VUE_DEVTOOLS_PLUGIN, Dm.NOT_INSTALLED_WITH_PROVIDE, Dm.NOT_COMPATIBLE_LEGACY_VUE_I18N, Dm.NOT_AVAILABLE_COMPOSITION_IN_LEGACY;
var km = /* #__PURE__*/ yd("__translateVNode"), Am = /* #__PURE__*/ yd("__datetimeParts"), jm = /* #__PURE__*/ yd("__numberParts"), Mm = /* #__PURE__*/ yd("__enableEmitter"), Nm = yd("__setPluralRules");
yd("__intlifyMeta");
var Pm = /* #__PURE__*/ yd("__injectWithOption"), Fm = {
	FALLBACK_TO_ROOT: 10,
	NOT_FOUND_PARENT_SCOPE: 11,
	IGNORE_OBJ_FLATTEN: 12,
	DEPRECATE_LEGACY_MODE: 13,
	DEPRECATE_TRANSLATE_CUSTOME_DIRECTIVE: 14,
	DUPLICATE_USE_I18N_CALLING: 15
};
Fm.FALLBACK_TO_ROOT, Fm.NOT_FOUND_PARENT_SCOPE, Fm.IGNORE_OBJ_FLATTEN, Fm.DEPRECATE_LEGACY_MODE, Fm.DEPRECATE_TRANSLATE_CUSTOME_DIRECTIVE, Fm.DUPLICATE_USE_I18N_CALLING;
function Im(e) {
	if (!Z(e) || Ef(e)) return e;
	for (let t in e) if (Nd(e, t)) {
		if (!t.includes(".")) Z(e[t]) && Im(e[t]);
		else {
			let n = t.split("."), r = n.length - 1, i = e, a = !1;
			for (let e = 0; e < r; e++) {
				if (n[e] === "__proto__") throw Error(`unsafe key: ${n[e]}`);
				if (n[e] in i || (i[n[e]] = K()), !Z(i[n[e]])) {
					a = !0;
					break;
				}
				i = i[n[e]];
			}
			if (a || (Ef(i) ? Wf.includes(n[r]) || delete e[t] : (i[n[r]] = e[t], delete e[t])), !Ef(i)) {
				let e = i[n[r]];
				Z(e) && Im(e);
			}
		}
	}
	return e;
}
function Lm(e, t) {
	let { messages: n, __i18n: r, messageResolver: i, flatJson: a } = t, o = Q(n) ? n : q(r) ? K() : { [e]: K() };
	if (q(r) && r.forEach((e) => {
		if ("locale" in e && "resource" in e) {
			let { locale: t, resource: n } = e;
			t ? (o[t] = o[t] || K(), Vd(n, o[t])) : Vd(n, o);
		} else Y(e) && Vd(JSON.parse(e), o);
	}), i == null && a) for (let e in o) Nd(o, e) && Im(o[e]);
	return o;
}
function Rm(e) {
	return W(Ks, null, e, 0);
}
function zm() {
	let e = "currentInstance";
	return e in hd ? hd[e] : wc();
}
var Bm = () => [], Vm = () => !1, Hm = 0;
function Um(e) {
	return ((t, n, r, i) => e(n, r, zm() || void 0, i));
}
function Wm(e = {}) {
	let { __root: t, __injectWithOption: n } = e, r = t === void 0, i = e.flatJson, a = vd ? xn : Sn, o = !X(e.inheritLocale) || e.inheritLocale, s = a(t && o ? t.locale.value : Y(e.locale) ? e.locale : Sp), c = a(t && o ? t.fallbackLocale.value : Y(e.fallbackLocale) || q(e.fallbackLocale) || Q(e.fallbackLocale) || e.fallbackLocale === !1 ? e.fallbackLocale : s.value), l = a(Lm(s.value, e)), u = a(Q(e.datetimeFormats) ? e.datetimeFormats : { [s.value]: {} }), d = a(Q(e.numberFormats) ? e.numberFormats : { [s.value]: {} }), f = t ? t.missingWarn : X(e.missingWarn) || Cd(e.missingWarn) ? e.missingWarn : !0, p = t ? t.fallbackWarn : X(e.fallbackWarn) || Cd(e.fallbackWarn) ? e.fallbackWarn : !0, m = t ? t.fallbackRoot : !X(e.fallbackRoot) || e.fallbackRoot, h = !!e.fallbackFormat, g = J(e.missing) ? e.missing : null, _ = J(e.missing) ? Um(e.missing) : null, v = J(e.postTranslation) ? e.postTranslation : null, y = t ? t.warnHtmlMessage : !X(e.warnHtmlMessage) || e.warnHtmlMessage, b = !!e.escapeParameter, x = t ? t.modifiers : Q(e.modifiers) ? e.modifiers : {}, S = e.pluralRules || t && t.pluralRules, C;
	C = (() => {
		r && Mp(null);
		let t = {
			version: Tm,
			locale: s.value,
			fallbackLocale: c.value,
			messages: l.value,
			modifiers: x,
			pluralRules: S,
			missing: _ === null ? void 0 : _,
			missingWarn: f,
			fallbackWarn: p,
			fallbackFormat: h,
			unresolving: !0,
			postTranslation: v === null ? void 0 : v,
			warnHtmlMessage: y,
			escapeParameter: b,
			messageResolver: e.messageResolver,
			messageCompiler: e.messageCompiler,
			__meta: { framework: "vue" }
		};
		t.datetimeFormats = u.value, t.numberFormats = d.value, t.__datetimeFormatters = Q(C) ? C.__datetimeFormatters : void 0, t.__numberFormatters = Q(C) ? C.__numberFormatters : void 0;
		let n = Fp(t);
		return r && Mp(n), n;
	})(), Rp(C, s.value, c.value);
	function w() {
		return [
			s.value,
			c.value,
			l.value,
			u.value,
			d.value
		];
	}
	let T = qc({
		get: () => s.value,
		set: (e) => {
			C.locale = e, s.value = e;
		}
	}), E = qc({
		get: () => c.value,
		set: (e) => {
			C.fallbackLocale = e, c.value = e, Rp(C, s.value, e);
		}
	}), D = qc(() => l.value), O = /* #__PURE__*/ qc(() => u.value), k = /* #__PURE__*/ qc(() => d.value);
	function A() {
		return J(v) ? v : null;
	}
	function ee(e) {
		v = e, C.postTranslation = e;
	}
	function te() {
		return g;
	}
	function ne(e) {
		e !== null && (_ = Um(e)), g = e, C.missing = _;
	}
	let re = (e, n, i, a, o, s) => {
		w();
		let c;
		try {
			r || (C.fallbackContext = t ? Np() : void 0), c = e(C);
		} finally {
			r || (C.fallbackContext = void 0);
		}
		if (i !== "translate exists" && G(c) && c === -1 || i === "translate exists" && !c) {
			let [e, r] = n();
			return t && m ? a(t) : o(e);
		}
		if (s(c)) return c;
		/* istanbul ignore next */
		throw Om(Dm.UNEXPECTED_RETURN_TYPE);
	};
	function j(...e) {
		return re((t) => Reflect.apply(om, null, [t, ...e]), () => dm(...e), "translate", (t) => Reflect.apply(t.t, t, [...e]), (e) => e, (e) => Y(e));
	}
	function ie(...e) {
		let [t, n, r] = e;
		if (r && !Z(r)) throw Om(Dm.INVALID_ARGUMENT);
		return j(t, n, Td({ resolvedMessage: !0 }, r || {}));
	}
	function ae(...e) {
		return re((t) => Reflect.apply(Hp, null, [t, ...e]), () => Wp(...e), "datetime format", (t) => Reflect.apply(t.d, t, [...e]), () => "", (e) => Y(e) || q(e));
	}
	function oe(...e) {
		return re((t) => Reflect.apply(Kp, null, [t, ...e]), () => Jp(...e), "number format", (t) => Reflect.apply(t.n, t, [...e]), () => "", (e) => Y(e) || q(e));
	}
	function se(e) {
		return e.map((e) => Y(e) || G(e) || X(e) ? Rm(String(e)) : e);
	}
	let M = {
		normalize: se,
		interpolate: (e) => e,
		type: "vnode"
	};
	function ce(...e) {
		return re((t) => {
			let n, r = t;
			try {
				r.processor = M, n = Reflect.apply(om, null, [r, ...e]);
			} finally {
				r.processor = null;
			}
			return n;
		}, () => dm(...e), "translate", (t) => t[km](...e), (e) => [Rm(e)], (e) => q(e));
	}
	function N(...e) {
		return re((t) => Reflect.apply(Kp, null, [t, ...e]), () => Jp(...e), "number format", (t) => t[jm](...e), Bm, (e) => Y(e) || q(e));
	}
	function le(...e) {
		return re((t) => Reflect.apply(Hp, null, [t, ...e]), () => Wp(...e), "datetime format", (t) => t[Am](...e), Bm, (e) => Y(e) || q(e));
	}
	function ue(e) {
		S = e, C.pluralRules = S;
	}
	function P(e, t) {
		return re(() => {
			if (!e) return !1;
			let n = Y(t) ? t : s.value, r = Y(t) ? [n] : op(C, c.value, n);
			for (let t = 0; t < r.length; t++) {
				let n = pe(r[t]), i = C.messageResolver(n, e);
				if (i === null && (i = n[e]), Ef(i) || am(i) || Y(i)) return !0;
			}
			return !1;
		}, () => [e], "translate exists", (n) => Reflect.apply(n.te, n, [e, t]), Vm, (e) => X(e));
	}
	function de(e) {
		let t = null, n = op(C, c.value, s.value);
		for (let r = 0; r < n.length; r++) {
			let i = l.value[n[r]] || {}, a = C.messageResolver(i, e);
			if (a != null) {
				t = a;
				break;
			}
		}
		return t;
	}
	function fe(e) {
		return de(e) ?? (t && t.tm(e) || {});
	}
	function pe(e) {
		return l.value[e] || {};
	}
	function me(e, t) {
		if (i) {
			let n = { [e]: t };
			for (let e in n) Nd(n, e) && Im(n[e]);
			t = n[e];
		}
		l.value[e] = t, C.messages = l.value;
	}
	function he(e, t) {
		l.value[e] = l.value[e] || {};
		let n = { [e]: t };
		if (i) for (let e in n) Nd(n, e) && Im(n[e]);
		t = n[e], Vd(t, l.value[e]), C.messages = l.value;
	}
	function ge(e) {
		return u.value[e] || {};
	}
	function _e(e, t) {
		u.value[e] = t, C.datetimeFormats = u.value, Gp(C, e, t);
	}
	function ve(e, t) {
		u.value[e] = Td(u.value[e] || {}, t), C.datetimeFormats = u.value, Gp(C, e, t);
	}
	function ye(e) {
		return d.value[e] || {};
	}
	function be(e, t) {
		d.value[e] = t, C.numberFormats = d.value, Yp(C, e, t);
	}
	function xe(e, t) {
		d.value[e] = Td(d.value[e] || {}, t), C.numberFormats = d.value, Yp(C, e, t);
	}
	Hm++, t && vd && (ni(t.locale, (e) => {
		o && (s.value = e, C.locale = e, Rp(C, s.value, c.value));
	}), ni(t.fallbackLocale, (e) => {
		o && (c.value = e, C.fallbackLocale = e, Rp(C, s.value, c.value));
	}));
	let F = {
		id: Hm,
		locale: T,
		fallbackLocale: E,
		get inheritLocale() {
			return o;
		},
		set inheritLocale(e) {
			o = e, e && t && (s.value = t.locale.value, c.value = t.fallbackLocale.value, Rp(C, s.value, c.value));
		},
		get availableLocales() {
			return Object.keys(l.value).sort();
		},
		messages: D,
		get modifiers() {
			return x;
		},
		get pluralRules() {
			return S || {};
		},
		get isGlobal() {
			return r;
		},
		get missingWarn() {
			return f;
		},
		set missingWarn(e) {
			f = e, C.missingWarn = f;
		},
		get fallbackWarn() {
			return p;
		},
		set fallbackWarn(e) {
			p = e, C.fallbackWarn = p;
		},
		get fallbackRoot() {
			return m;
		},
		set fallbackRoot(e) {
			m = e;
		},
		get fallbackFormat() {
			return h;
		},
		set fallbackFormat(e) {
			h = e, C.fallbackFormat = h;
		},
		get warnHtmlMessage() {
			return y;
		},
		set warnHtmlMessage(e) {
			y = e, C.warnHtmlMessage = e;
		},
		get escapeParameter() {
			return b;
		},
		set escapeParameter(e) {
			b = e, C.escapeParameter = e;
		},
		t: j,
		getLocaleMessage: pe,
		setLocaleMessage: me,
		mergeLocaleMessage: he,
		getPostTranslationHandler: A,
		setPostTranslationHandler: ee,
		getMissingHandler: te,
		setMissingHandler: ne,
		[Nm]: ue
	};
	return F.datetimeFormats = O, F.numberFormats = k, F.rt = ie, F.te = P, F.tm = fe, F.d = ae, F.n = oe, F.getDateTimeFormat = ge, F.setDateTimeFormat = _e, F.mergeDateTimeFormat = ve, F.getNumberFormat = ye, F.setNumberFormat = be, F.mergeNumberFormat = xe, F[Pm] = n, F[km] = ce, F[Am] = le, F[jm] = N, F;
}
var Gm = "vue-i18n: composer properties", Km = {
	"vue-devtools-plugin-vue-i18n": "Vue I18n DevTools",
	"vue-i18n-resource-inspector": "Vue I18n DevTools",
	"vue-i18n-timeline": "Vue I18n"
}, qm = { "vue-i18n-resource-inspector": "Search for scopes ..." }, Jm = { "vue-i18n-timeline": 16764185 }, Ym;
async function Xm(e, t) {
	return new Promise((n, r) => {
		try {
			wm({
				id: "vue-devtools-plugin-vue-i18n",
				label: Km["vue-devtools-plugin-vue-i18n"],
				packageName: "vue-i18n",
				homepage: "https://vue-i18n.intlify.dev",
				logo: "https://vue-i18n.intlify.dev/vue-i18n-devtools-logo.png",
				componentStateTypes: [Gm],
				app: e
			}, (r) => {
				Ym = r, r.on.visitComponentTree(({ componentInstance: e, treeNode: n }) => {
					Qm(e, n, t);
				}), r.on.inspectComponent(({ componentInstance: e, instanceData: n }) => {
					e.__VUE_I18N__ && n && (t.mode === "legacy" ? e.__VUE_I18N__ !== t.global.__composer && $m(n, e.__VUE_I18N__) : $m(n, e.__VUE_I18N__));
				}), r.addInspector({
					id: "vue-i18n-resource-inspector",
					label: Km["vue-i18n-resource-inspector"],
					icon: "language",
					treeFilterPlaceholder: qm["vue-i18n-resource-inspector"]
				}), r.on.getInspectorTree((n) => {
					n.app === e && n.inspectorId === "vue-i18n-resource-inspector" && ah(n, t);
				});
				let i = /* @__PURE__ */ new Map();
				r.on.getInspectorState(async (n) => {
					if (n.app === e && n.inspectorId === "vue-i18n-resource-inspector") {
						if (r.unhighlightElement(), ch(n, t), n.nodeId === "global") {
							if (!i.has(n.app)) {
								let [e] = await r.getComponentInstances(n.app);
								i.set(n.app, e);
							}
							r.highlightElement(i.get(n.app));
						} else {
							let e = oh(n.nodeId, t);
							e && r.highlightElement(e);
						}
					}
				}), r.on.editInspectorState((n) => {
					n.app === e && n.inspectorId === "vue-i18n-resource-inspector" && dh(n, t);
				}), r.addTimelineLayer({
					id: "vue-i18n-timeline",
					label: Km["vue-i18n-timeline"],
					color: Jm["vue-i18n-timeline"]
				}), n(!0);
			});
		} catch (e) {
			console.error(e), r(!1);
		}
	});
}
function Zm(e) {
	return e.type.name || e.type.displayName || e.type.__file || "Anonymous";
}
function Qm(e, t, n) {
	let r = n.mode === "composition" ? n.global : n.global.__composer;
	if (e && e.__VUE_I18N__ && e.__VUE_I18N__ !== r) {
		let n = {
			label: `i18n (${Zm(e)} Scope)`,
			textColor: 0,
			backgroundColor: 16764185
		};
		t.tags.push(n);
	}
}
function $m(e, t) {
	let n = Gm;
	e.state.push({
		type: n,
		key: "locale",
		editable: !0,
		value: t.locale.value
	}), e.state.push({
		type: n,
		key: "availableLocales",
		editable: !1,
		value: t.availableLocales
	}), e.state.push({
		type: n,
		key: "fallbackLocale",
		editable: !0,
		value: t.fallbackLocale.value
	}), e.state.push({
		type: n,
		key: "inheritLocale",
		editable: !0,
		value: t.inheritLocale
	}), e.state.push({
		type: n,
		key: "messages",
		editable: !1,
		value: eh(t.messages.value)
	}), e.state.push({
		type: n,
		key: "datetimeFormats",
		editable: !1,
		value: t.datetimeFormats.value
	}), e.state.push({
		type: n,
		key: "numberFormats",
		editable: !1,
		value: t.numberFormats.value
	});
}
function eh(e) {
	let t = {};
	return Object.keys(e).forEach((n) => {
		let r = e[n];
		J(r) && "source" in r ? t[n] = ih(r) : Ef(r) && r.loc && r.loc.source ? t[n] = r.loc.source : Z(r) ? t[n] = eh(r) : t[n] = r;
	}), t;
}
var th = {
	"<": "&lt;",
	">": "&gt;",
	"\"": "&quot;",
	"&": "&amp;"
};
function nh(e) {
	return e.replace(/[<>"&]/g, rh);
}
function rh(e) {
	return th[e] || e;
}
function ih(e) {
	return { _custom: {
		type: "function",
		display: `<span>ƒ</span> ${e.source ? `("${nh(e.source)}")` : "(?)"}`
	} };
}
function ah(e, t) {
	e.rootNodes.push({
		id: "global",
		label: "Global Scope"
	});
	let n = t.mode === "composition" ? t.global : t.global.__composer;
	for (let [r, i] of t.__instances) {
		let a = t.mode === "composition" ? i : i.__composer;
		n !== a && e.rootNodes.push({
			id: a.id.toString(),
			label: `${Zm(r)} Scope`
		});
	}
}
function oh(e, t) {
	let n = null;
	if (e !== "global") {
		for (let [r, i] of t.__instances.entries()) if (i.id.toString() === e) {
			n = r;
			break;
		}
	}
	return n;
}
function sh(e, t) {
	if (e === "global") return t.mode === "composition" ? t.global : t.global.__composer;
	{
		let n = Array.from(t.__instances.values()).find((t) => t.id.toString() === e);
		return n ? t.mode === "composition" ? n : n.__composer : null;
	}
}
function ch(e, t) {
	let n = sh(e.nodeId, t);
	return n && (e.state = lh(n)), null;
}
function lh(e) {
	let t = {}, n = "Locale related info";
	t[n] = [
		{
			type: n,
			key: "locale",
			editable: !0,
			value: e.locale.value
		},
		{
			type: n,
			key: "fallbackLocale",
			editable: !0,
			value: e.fallbackLocale.value
		},
		{
			type: n,
			key: "availableLocales",
			editable: !1,
			value: e.availableLocales
		},
		{
			type: n,
			key: "inheritLocale",
			editable: !0,
			value: e.inheritLocale
		}
	];
	let r = "Locale messages info";
	t[r] = [{
		type: r,
		key: "messages",
		editable: !1,
		value: eh(e.messages.value)
	}];
	{
		let n = "Datetime formats info";
		t[n] = [{
			type: n,
			key: "datetimeFormats",
			editable: !1,
			value: e.datetimeFormats.value
		}];
		let r = "Datetime formats info";
		t[r] = [{
			type: r,
			key: "numberFormats",
			editable: !1,
			value: e.numberFormats.value
		}];
	}
	return t;
}
function uh(e, t) {
	if (Ym) {
		let n;
		t && "groupId" in t && (n = t.groupId, delete t.groupId), Ym.addTimelineEvent({
			layerId: "vue-i18n-timeline",
			event: {
				title: e,
				groupId: n,
				time: Date.now(),
				meta: {},
				data: t || {},
				logType: e === "compile-error" ? "error" : e === "fallback" || e === "missing" ? "warning" : "default"
			}
		});
	}
}
function dh(e, t) {
	let n = sh(e.nodeId, t);
	if (n) {
		let [t] = e.path;
		t === "locale" && Y(e.state.value) ? n.locale.value = e.state.value : t === "fallbackLocale" && (Y(e.state.value) || q(e.state.value) || Z(e.state.value)) ? n.fallbackLocale.value = e.state.value : t === "inheritLocale" && X(e.state.value) && (n.inheritLocale = e.state.value);
	}
}
var fh = {
	tag: { type: [String, Object] },
	locale: { type: String },
	scope: {
		type: String,
		validator: (e) => e === "parent" || e === "global",
		default: "parent"
	},
	i18n: { type: Object }
};
Td({
	keypath: {
		type: String,
		required: !0
	},
	plural: {
		type: [Number, String],
		validator: (e) => G(e) || !isNaN(e)
	}
}, fh), Td({
	value: {
		type: Number,
		required: !0
	},
	format: { type: [String, Object] }
}, fh);
function ph(e = {}) {
	let t = !X(e.globalInjection) || e.globalInjection, n = /* @__PURE__ */ new Map(), [r, i] = mh(e, !1), a = /* #__PURE__*/ yd("");
	function o(e) {
		return n.get(e) || null;
	}
	function s(e, t) {
		n.set(e, t);
	}
	function c(e) {
		n.delete(e);
	}
	let l = {
		get mode() {
			return "composition";
		},
		async install(e, ...n) {
			if (__VUE_PROD_DEVTOOLS__ && (e.__VUE_I18N__ = l), e.__VUE_I18N_SYMBOL__ = a, e.provide(e.__VUE_I18N_SYMBOL__, l), Q(n[0])) {
				let e = n[0];
				l.__composerExtend = e.__composerExtend, l.__vueI18nExtend = e.__vueI18nExtend;
			}
			let r = null;
			t && (r = _h(e, l.global));
			let o = e.unmount;
			if (e.unmount = () => {
				r && r(), l.dispose(), o();
			}, __VUE_PROD_DEVTOOLS__) {
				if (!await Xm(e, l)) throw Om(Dm.CANNOT_SETUP_VUE_DEVTOOLS_PLUGIN);
				let t = zd();
				{
					let e = i;
					e[Mm] && e[Mm](t);
				}
				t.on("*", uh);
			}
		},
		get global() {
			return i;
		},
		dispose() {
			r.stop();
		},
		__instances: n,
		__getInstance: o,
		__setInstance: s,
		__deleteInstance: c
	};
	return l;
}
function mh(e, t) {
	let n = Ke(), r = n.run(() => Wm(e));
	if (r == null) throw Om(Dm.UNEXPECTED_ERROR);
	return [n, r];
}
var hh = [
	"locale",
	"fallbackLocale",
	"availableLocales"
], gh = [
	"t",
	"rt",
	"d",
	"n",
	"tm",
	"te"
];
function _h(e, t) {
	let n = Object.create(null);
	return hh.forEach((e) => {
		let r = Object.getOwnPropertyDescriptor(t, e);
		if (!r) throw Om(Dm.UNEXPECTED_ERROR);
		let i = /* @__PURE__ */ z(r.value) ? {
			get() {
				return r.value.value;
			},
			set(e) {
				r.value.value = e;
			}
		} : { get() {
			return r.get && r.get();
		} };
		Object.defineProperty(n, e, i);
	}), e.config.globalProperties.$i18n = n, gh.forEach((n) => {
		let r = Object.getOwnPropertyDescriptor(t, n);
		if (!r || !r.value) throw Om(Dm.UNEXPECTED_ERROR);
		Object.defineProperty(e.config.globalProperties, `$${n}`, r);
	}), () => {
		delete e.config.globalProperties.$i18n, gh.forEach((t) => {
			delete e.config.globalProperties[`$${t}`];
		});
	};
}
Td({
	value: {
		type: [Number, Date],
		required: !0
	},
	format: { type: [String, Object] }
}, fh), Em(), Ep($f), Op(yp), Ap(op);
//#endregion
//#region src/i18n/locales/en.json
var vh = {
	"android.browser.errors.applicationUnavailable": "No application can open this link.",
	"android.browser.errors.browserUnavailable": "No browser is available to open this link.",
	"android.browser.errors.certificate": "The HTTPS certificate could not be verified. Check the tunnel certificate and your phone's date.",
	"android.browser.errors.engineStart": "{engine} could not start. Check the engine installation, then reopen TwiCC.",
	"android.browser.errors.httpStatus": "The server returned HTTP {status}. Check your tunnel or server, then retry.",
	"android.browser.errors.instanceRemoved": "This instance is no longer saved.",
	"android.browser.errors.linkUnsupported": "This link type is not supported.",
	"android.browser.errors.pageBlocked": "This page cannot open inside TwiCC. Retry to return to your server.",
	"android.browser.errors.rendererStopped": "The page stopped unexpectedly. Retry to reopen TwiCC.",
	"android.browser.errors.sessionClosed": "The browser session is closed.",
	"android.browser.errors.unreachable": "Cannot reach {name}. Check your connection and HTTPS tunnel, then retry.",
	"android.browser.errors.webviewProfiles": "Update Android System WebView or Chrome to use separate instances.",
	"android.browser.menuDescription": "Android app menu for {name}",
	"android.browser.version": "TwiCC {version} · {engine}",
	"android.downloads.browserRequired": "This download needs a browser. Open the page in your browser to save blob or data exports.",
	"android.downloads.errors.failed": "Download failed. Check your connection and try again.",
	"android.downloads.errors.saveUnavailable": "This download cannot be saved. Try opening the page in your browser.",
	"android.downloads.errors.startFailed": "The download could not start. Try opening this page in your browser.",
	"android.downloads.saved": "Saved {filename} to Downloads.",
	"android.downloads.saving": "Saving {filename} to Downloads…",
	"android.downloads.started": "Download started. Check Android's Downloads notification.",
	"android.files.errors.folderUnsupported": "Folder uploads are not available. Select individual files instead.",
	"android.files.errors.pickerUnavailable": "No file picker is available.",
	"android.files.errors.readFailed": "The selected files could not be read. Try again.",
	"android.instances.add": "Add instance",
	"android.instances.addressHint": "HTTPS only. A new address starts with a fresh login.",
	"android.instances.addressLabel": "Server address",
	"android.instances.editDescription": "Edit {name}",
	"android.instances.editTitle": "Edit instance",
	"android.instances.emptyBody": "Add the address of your TwiCC server to get started.",
	"android.instances.emptyTitle": "No instances yet",
	"android.instances.errors.duplicate": "This server address is already saved.",
	"android.instances.errors.httpsRequired": "Use an HTTPS address, such as https://twicc.example.com.",
	"android.instances.errors.invalidAddress": "Enter a valid HTTPS address.",
	"android.instances.errors.invalidPort": "Enter a valid port number.",
	"android.instances.errors.originRequired": "Use the server address without credentials, a query, or a fragment.",
	"android.instances.errors.rootRequired": "Use the server root address, without a page path.",
	"android.instances.lastUsed": "Last used",
	"android.instances.nameLabel": "Name (optional)",
	"android.instances.openDescription": "Open {name}, {address}",
	"android.instances.remove": "Remove",
	"android.instances.removeDescription": "Remove {name}",
	"android.instances.removeMessage": "Remove this address and request deletion of its login and Web storage in each engine. The server is unchanged.",
	"android.instances.removeTitle": "Remove {name}?",
	"android.instances.saved": "Saved instances",
	"android.instances.subtitle": "Connect to your existing TwiCC server through an HTTPS tunnel.",
	"android.instances.title": "TwiCC",
	"android.language.errors.changed": "The app language changed. Select the language again.",
	"android.language.errors.invalidRevision": "The app language request is invalid. Reload this page and try again.",
	"android.language.errors.revisionExhausted": "The app language cannot change.",
	"android.language.errors.saveFailed": "Could not save the app language. Try again.",
	"android.language.errors.staleDocument": "Reload this page before changing the app language.",
	"android.language.errors.unsupported": "This language is unavailable in the Android app. Update the app and try again.",
	"android.language.errors.updateApp": "Update the Android app to synchronize the interface language.",
	"android.language.errors.updateServer": "Update this TwiCC server to synchronize the interface language.",
	"android.push.channels.attention": "Questions and approvals",
	"android.push.channels.finished": "Finished work",
	"android.push.channels.peer": "Peer messages and requests",
	"android.push.distributorLabel": "TwiCC notifications",
	"android.push.errors.updateApp": "Android notifications are unavailable. Update the Android app and try again.",
	"android.push.errors.updateServer": "Update this TwiCC server to use detailed Android notifications. Until then, notifications show a generic message.",
	"android.push.extraUsageBody": "{sentence}\n{usage}",
	"android.push.finishedWithShells": "{finished} — {shells}",
	"android.push.genericBody": "Open TwiCC to view this notification.",
	"android.push.genericTitle": "TwiCC notification",
	"android.push.peerBody": "\"{title}\"\n{preview}",
	"android.push.peerBodyWithProject": "{message}\nProject: {project}",
	"android.push.peerBodyWithSession": "{message}\nSession: {session}",
	"android.push.peerRequestBody": "{peer} wants to pair with your instance.\nAddress: {address}",
	"android.push.projectWithParent": "{parent} › {project}",
	"android.push.soundTitle": "TwiCC — {sound}",
	"android.push.titleWithInstance": "{title} · {instance}",
	"android.share.addInstanceFirst": "Add a TwiCC instance first.",
	"android.share.cancelled": "Share cancelled.",
	"android.share.chooserTitle": "Share to which TwiCC?",
	"android.share.errors.unknownShare": "This share is no longer available.",
	"android.share.errors.updateApp": "Update the TwiCC app to share files.",
	"android.share.filesRejected": "{count} file could not be shared. | {count} files could not be shared.",
	"android.share.interrupted": "The share was interrupted. Share again.",
	"android.share.nothingToShare": "Nothing to share.",
	"android.share.shareAgain": "Share again.",
	"android.share.textFailed": "Text could not be shared.",
	"android.share.updateServer": "Update the TwiCC server to share files.",
	"android.speech.batteryAdvice": "You can use timeline listening without changing battery settings. Android may delay or interrupt speech in the background or with the screen off. Allow unrestricted battery use for TwiCC to improve background listening. You can change this later in Android Settings → Apps → TwiCC → Battery.\n\nContinue without changes to start now, or open Settings and then enable listening again.",
	"android.speech.batteryTitle": "Timeline listening and battery",
	"android.speech.channel": "Timeline speech",
	"android.speech.continueWithoutChanges": "Continue without changes",
	"android.speech.errors.androidStopped": "Android stopped speech. Start it again.",
	"android.speech.errors.audioEmpty": "TTS audio is empty",
	"android.speech.errors.audioFormat": "Unsupported speech audio format",
	"android.speech.errors.audioRequest": "TTS request failed ({status})",
	"android.speech.errors.audioStorage": "Could not store the speech audio on this device",
	"android.speech.errors.batteryChoiceRequired": "Choose how to continue in the battery advice dialog.",
	"android.speech.errors.changeFailed": "Could not change speech playback. Reload the page and try again.",
	"android.speech.errors.cookieSupport": "Native speech requires a WebView with GET_COOKIE_INFO support. Update Android System WebView.",
	"android.speech.errors.credentialsUnavailable": "Reopen this instance, then start speech again.",
	"android.speech.errors.failed": "Speech failed",
	"android.speech.errors.generationFailed": "Speech generation failed",
	"android.speech.errors.instanceChanged": "The active instance changed.",
	"android.speech.errors.instanceClosed": "The active instance was closed. Start speech again to continue.",
	"android.speech.errors.instanceRequired": "Open a saved instance before starting speech.",
	"android.speech.errors.interrupted": "Audio playback was interrupted.",
	"android.speech.errors.playbackChanged": "Speech playback changed. Try again.",
	"android.speech.errors.playbackFailed": "Audio playback could not start.",
	"android.speech.errors.retryPlayback": "Could not reach TwiCC. Start playback again.",
	"android.speech.errors.staleDocument": "Reload this page, then try speech again.",
	"android.speech.errors.staleSession": "This notification belongs to an old speech session.",
	"android.speech.errors.stopping": "Speech is stopping. Wait a moment, then try again.",
	"android.speech.errors.updateRequired": "Speech is unavailable. Update the Android app and try again.",
	"android.speech.errors.visibleRequired": "Open TwiCC before starting speech.",
	"android.speech.notificationTitle": "{name} · Speech",
	"android.speech.notificationsRequired": "Enable speech notifications to use background Skip and Stop all controls. Then start speech again.",
	"android.speech.openSettings": "Open Settings",
	"android.speech.pauseTimeline": "Pause",
	"android.speech.preparing": "Preparing",
	"android.speech.reading": "Reading",
	"android.speech.reconnecting": "Reconnecting",
	"android.speech.recoveryAnnouncement": "Connection restored. Messages received during the interruption will not be read. Automatic reading resumes.",
	"android.speech.resumeTimeline": "Resume",
	"android.speech.settingsTitle": "Speech settings required",
	"android.speech.skip": "Skip",
	"android.speech.stopAll": "Stop",
	"android.speech.stopping": "Stopping",
	"android.speech.timelinePaused": "Timeline reading paused",
	"android.speech.waiting": "Waiting",
	"backend.tts.adaptationStopped": "The text adaptation stopped before the end",
	"backend.tts.apiKeyRequired": "TWICC_OPENROUTER_API_KEY is not set. Add it to {path} and restart TwiCC.",
	"backend.tts.audioCut": "The audio stopped before the end",
	"backend.tts.audioExpired": "The audio expired before playback",
	"backend.tts.audioGone": "The audio is no longer available",
	"backend.tts.authenticationExpired": "Authentication expired. Open TwiCC and sign in again.",
	"backend.tts.catchupIncomplete": "Some messages could not be loaded. Turn timeline reading on again.",
	"backend.tts.chooseMp3": "The script output looks like MP3: choose MP3",
	"backend.tts.chooseWav": "The script output looks like WAV: choose WAV",
	"backend.tts.commandMissing": "This script config has no command",
	"backend.tts.configMatches": "'config_id' must equal 'script_id'",
	"backend.tts.configNotSaved": "This config is not saved yet: try again",
	"backend.tts.configNotValidated": "This script config is not validated: test it again in the settings",
	"backend.tts.configurationUnavailable": "Text-to-speech is unavailable. Check the active configuration.",
	"backend.tts.failed": "Text-to-speech failed",
	"backend.tts.fieldString": "'{field}' must be a string",
	"backend.tts.flacUnsupported": "The script output looks like FLAC audio, which TwiCC does not play",
	"backend.tts.formatChoices": "'response_format' must be one of: {choices}",
	"backend.tts.invalidCommand": "Speech could not start. Reload the page and try again.",
	"backend.tts.modelRequired": "'model' must be a non-empty string",
	"backend.tts.mp4Unsupported": "The script output looks like MP4 audio, which TwiCC does not play",
	"backend.tts.noAudio": "The script gave no audio",
	"backend.tts.notMp3": "The script output is not MP3",
	"backend.tts.notWav": "The script output is not WAV",
	"backend.tts.nothingToRead": "There is nothing to read aloud in this text",
	"backend.tts.oggUnsupported": "The script output looks like Ogg audio, which TwiCC does not play",
	"backend.tts.openrouterStatus": "OpenRouter returned HTTP {status}",
	"backend.tts.openrouterTimeout": "OpenRouter did not answer in time",
	"backend.tts.openrouterUnreachable": "Could not reach OpenRouter",
	"backend.tts.originChoices": "'origin' must be one of: {choices}",
	"backend.tts.partFormatChanged": "The audio format changed between two parts of the text",
	"backend.tts.pcmRateRequired": "This script config needs a sample rate for PCM",
	"backend.tts.provider400Hint": "Provider returned 400. Check the model, the voice, the format and the text length.",
	"backend.tts.scopeUnavailable": "Timeline reading stopped. Choose another timeline.",
	"backend.tts.scriptAudioLarge": "The script audio is too large",
	"backend.tts.scriptExit": "The script failed (exit status {status})",
	"backend.tts.scriptId": "'script_id' must be a non-empty string",
	"backend.tts.scriptMissing": "This script config does not exist",
	"backend.tts.scriptOutputPath": "The script output is not one absolute path",
	"backend.tts.scriptPathReused": "The script returned the same path twice",
	"backend.tts.scriptSignal": "The script was stopped by signal {signal}",
	"backend.tts.scriptStalled": "The script stopped sending audio",
	"backend.tts.scriptStart": "The script could not start",
	"backend.tts.scriptUnreadable": "The script file cannot be read",
	"backend.tts.sessionLost": "Speech stopped. Start playback or turn on timeline reading again.",
	"backend.tts.speedNumber": "'speed' must be a finite positive number",
	"backend.tts.stopped": "Text-to-speech stopped",
	"backend.tts.summaryChanged": "The saved summary changed. Refresh it before reading.",
	"backend.tts.summaryFingerprint": "'summary_result_hash' must be the saved result fingerprint",
	"backend.tts.summaryGone": "The summary is no longer available",
	"backend.tts.summaryHandle": "'summary_id' must be a non-empty handle",
	"backend.tts.summaryHashRequiresSaved": "'summary_result_hash' requires 'saved_summary_id'",
	"backend.tts.summaryReference": "A summary needs exactly one reference, without text or a configuration test",
	"backend.tts.summarySavedGone": "The saved summary is no longer available",
	"backend.tts.summarySavedId": "'saved_summary_id' must be a positive integer",
	"backend.tts.summaryStopped": "The summary stopped before the end",
	"backend.tts.textRequired": "'text' must be a non-empty string",
	"backend.tts.textTooLong": "The text is too long to send",
	"backend.tts.wav16bit": "The script WAV is not 16-bit PCM",
	"backend.tts.wavFormat": "The script WAV has an unsupported sample rate or channel count",
	"common.actions.cancel": "Cancel",
	"common.actions.ok": "OK",
	"common.actions.retry": "Retry",
	"common.actions.save": "Save",
	"common.android.errors.actionFailed": "Could not complete this action. Reload this page and try again.",
	"common.android.errors.closed": "The connection to the Android app closed. Reload this page and try again.",
	"common.android.errors.invalidNotification": "Invalid notification target.",
	"common.android.errors.speechPreparing": "Speech is getting ready. Try again in a moment.",
	"common.android.errors.tooLarge": "This action contains too much data. Try a smaller selection.",
	"common.android.errors.unreachable": "Could not contact the Android app. Reload this page and try again.",
	"common.labels.unknown": "Unknown",
	"common.sessionCount": "{count} session | {count} sessions",
	"composer.status.startingProvider": "Starting {provider} process...",
	"navigation.android.active": "Active",
	"navigation.android.browser": "Open in browser",
	"navigation.android.copyUrl": "Copy current URL",
	"navigation.android.forceRefresh": "Reload page (bypass cache)",
	"navigation.android.manage": "Manage instances",
	"navigation.android.menu": "Android app menu",
	"navigation.android.refresh": "Refresh",
	"navigation.android.refreshHint": "Reload this page and bypass its resource cache. Your login and preferences stay saved. Unsaved text may be lost.",
	"navigation.android.refreshQuestion": "Force refresh?",
	"navigation.android.reload": "Reload page",
	"navigation.android.serverHome": "Server home",
	"navigation.android.unsupportedState": "Unsupported Android app state.",
	"navigation.android.urlCopied": "URL copied",
	"peer.toast.unnamedInstance": "An instance",
	"project.projectless.sessions": "Projectless sessions",
	"session.notifications.activityTimeout": "{provider} stopped: no activity for 3 hours",
	"session.notifications.agentStoppedBeforeAck": "The agent stopped before confirming your message was received.",
	"session.notifications.approval": "🖐️ {provider} needs your approval",
	"session.notifications.attention": "{provider} needs your attention",
	"session.notifications.body": "Project: {project}\nSession: {session}",
	"session.notifications.creditsRemaining": "{count} credit remaining. | {count} credits remaining.",
	"session.notifications.creditsUsed": "{used} credit used. | {used} credits used.",
	"session.notifications.creditsUsedOf": "{used} of {limit} credit used. | {used} of {limit} credits used.",
	"session.notifications.enabledLabel": "Notifications on",
	"session.notifications.errors.update": "Failed to update session notifications",
	"session.notifications.extraUsageSentence": "{provider} is currently drawing from your extra usage credit, billed on top of your plan.",
	"session.notifications.extraUsageTitle": "{provider} — Extra usage started",
	"session.notifications.finished": "{provider} finished working",
	"session.notifications.instance": "an instance",
	"session.notifications.invalidTitle": "Invalid title",
	"session.notifications.invalidTitleDetail": "Invalid session title: {error}",
	"session.notifications.invalidTitleUnknown": "Invalid session title: Unknown error",
	"session.notifications.moneyUsed": "{used} {currency} used.",
	"session.notifications.moneyUsedOf": "{used} of {limit} {currency} used.",
	"session.notifications.mute": "Mute",
	"session.notifications.muteTooltip": "Notifications on — click to silence the \"finished working\" notification and stop this session showing as unread",
	"session.notifications.mutedLabel": "Muted",
	"session.notifications.notConnected": "Not connected",
	"session.notifications.peerAccepted": "\"{peer}\" accepted your peer request",
	"session.notifications.peerDelivered": "Your message{title} to \"{peer}\" was delivered",
	"session.notifications.peerDone": "\"{peer}\" marked your message{title} as done",
	"session.notifications.peerMessage": "Message from {peer}",
	"session.notifications.peerRefused": "Your message{title} to \"{peer}\" was refused",
	"session.notifications.peerReply": "Reply from {peer}",
	"session.notifications.peerRequest": "Peer request",
	"session.notifications.peerRequestFrom": "Peer request from {peer}",
	"session.notifications.peerVerification": "\"{peer}\" accepted your request — complete the code verification to activate",
	"session.notifications.providerDisabled": "Cannot send to {provider}: it is disabled. Enable it from Settings → Providers.",
	"session.notifications.question": "🖐️ {provider} has a question for you",
	"session.notifications.settingsInvalid": "A settings value is invalid.",
	"session.notifications.shells": "{count} background shell still running | {count} background shells still running",
	"session.notifications.startTimeout": "{provider} stopped: failed to start within 1 minute",
	"session.notifications.terminated": "{provider} terminated due to error",
	"session.notifications.turnFinished": "{provider} finished its turn",
	"session.notifications.unknownError": "Unknown error",
	"session.notifications.unmuteTooltip": "Muted — click to restore the \"finished working\" notification and the unread flag",
	"session.notifications.updateAvailable": "TwiCC v{version} is available",
	"session.notifications.viewChanges": "View changes",
	"session.speech.errors.cut": "The audio stopped before the end",
	"session.speech.errors.gone": "The audio is no longer available",
	"session.speech.errors.identityRequired": "A summary identity is required",
	"session.speech.errors.initializing": "Native speech is initializing. Try again.",
	"session.speech.errors.nativeUnavailable": "Native speech is unavailable. Reopen this page.",
	"session.speech.errors.noConfig": "No active text-to-speech config",
	"session.speech.errors.refused": "The browser refused to play the audio",
	"session.speech.errors.requestFailed": "Request failed ({status})",
	"session.speech.errors.startFailed": "Speech could not start. Reload the page and try again.",
	"session.speech.errors.summaryGone": "The summary is no longer available",
	"session.speech.errors.unavailable": "Speech is unavailable. Reload the page and try again.",
	"session.speech.errors.unreachable": "Could not reach TwiCC",
	"settings.general.language.label": "Language",
	"settings.notifications.sounds.beep": "Beep",
	"settings.notifications.sounds.bloop": "Bloop",
	"settings.notifications.sounds.chime": "Chime",
	"settings.notifications.sounds.knock": "Knock",
	"settings.notifications.sounds.ping": "Ping",
	"settings.notifications.sounds.pop": "Pop",
	"settings.notifications.sounds.ripple": "Ripple",
	"settings.notifications.sounds.signal": "Signal",
	"settings.notifications.sounds.sweep": "Sweep",
	"settings.notifications.sounds.tink": "Tink",
	"settings.notifications.targets.extraUsage": "Extra usage",
	"workspace.projectCount": "{count} project | {count} projects"
}, yh, bh = o((() => {
	yh = {
		"android.browser.errors.applicationUnavailable": "Keine Anwendung kann diesen Link öffnen.",
		"android.browser.errors.browserUnavailable": "Kein Browser ist verfügbar, um diesen Link zu öffnen.",
		"android.browser.errors.certificate": "Das HTTPS-Zertifikat konnte nicht geprüft werden. Prüfe das Tunnelzertifikat und das Datum deines Telefons.",
		"android.browser.errors.engineStart": "{engine} konnte nicht starten. Prüfe die Installation der Engine und öffne TwiCC erneut.",
		"android.browser.errors.httpStatus": "Der Server hat HTTP {status} zurückgegeben. Prüfe deinen Tunnel oder Server und versuche es erneut.",
		"android.browser.errors.instanceRemoved": "Diese Instanz ist nicht mehr gespeichert.",
		"android.browser.errors.linkUnsupported": "Dieser Linktyp wird nicht unterstützt.",
		"android.browser.errors.pageBlocked": "Diese Seite kann nicht in TwiCC geöffnet werden. Versuche es erneut, um zu deinem Server zurückzukehren.",
		"android.browser.errors.rendererStopped": "Die Seite wurde unerwartet gestoppt. Versuche erneut, TwiCC zu öffnen.",
		"android.browser.errors.sessionClosed": "Die Browser-Sitzung ist geschlossen.",
		"android.browser.errors.unreachable": "{name} ist nicht erreichbar. Prüfe deine Verbindung und den HTTPS-Tunnel und versuche es erneut.",
		"android.browser.errors.webviewProfiles": "Aktualisiere Android System WebView oder Chrome, um getrennte Instanzen zu verwenden.",
		"android.browser.menuDescription": "Android-App-Menü für {name}",
		"android.browser.version": "TwiCC {version} · {engine}",
		"android.downloads.browserRequired": "Dieser Download benötigt einen Browser. Öffne die Seite in deinem Browser, um Blob- oder Datenexporte zu speichern.",
		"android.downloads.errors.failed": "Download fehlgeschlagen. Prüfe deine Verbindung und versuche es erneut.",
		"android.downloads.errors.saveUnavailable": "Dieser Download kann nicht gespeichert werden. Öffne die Seite in deinem Browser.",
		"android.downloads.errors.startFailed": "Der Download konnte nicht starten. Öffne diese Seite in deinem Browser.",
		"android.downloads.saved": "{filename} wurde in Downloads gespeichert.",
		"android.downloads.saving": "{filename} wird in Downloads gespeichert…",
		"android.downloads.started": "Download gestartet. Prüfe die Download-Benachrichtigung von Android.",
		"android.files.errors.folderUnsupported": "Ordner-Uploads sind nicht verfügbar. Wähle stattdessen einzelne Dateien aus.",
		"android.files.errors.pickerUnavailable": "Keine Dateiauswahl ist verfügbar.",
		"android.files.errors.readFailed": "Die ausgewählten Dateien konnten nicht gelesen werden. Versuche es erneut.",
		"android.instances.add": "Instanz hinzufügen",
		"android.instances.addressHint": "Nur HTTPS. Eine neue Adresse beginnt mit einer neuen Anmeldung.",
		"android.instances.addressLabel": "Serveradresse",
		"android.instances.editDescription": "{name} bearbeiten",
		"android.instances.editTitle": "Instanz bearbeiten",
		"android.instances.emptyBody": "Füge die Adresse deines TwiCC-Servers hinzu, um zu starten.",
		"android.instances.emptyTitle": "Noch keine Instanzen",
		"android.instances.errors.duplicate": "Diese Serveradresse ist bereits gespeichert.",
		"android.instances.errors.httpsRequired": "Verwende eine HTTPS-Adresse, etwa https://twicc.example.com.",
		"android.instances.errors.invalidAddress": "Gib eine gültige HTTPS-Adresse ein.",
		"android.instances.errors.invalidPort": "Gib eine gültige Portnummer ein.",
		"android.instances.errors.originRequired": "Verwende die Serveradresse ohne Zugangsdaten, Abfrage oder Fragment.",
		"android.instances.errors.rootRequired": "Verwende die Stammadresse des Servers ohne Seitenpfad.",
		"android.instances.lastUsed": "Zuletzt verwendet",
		"android.instances.nameLabel": "Name (optional)",
		"android.instances.openDescription": "{name}, {address} öffnen",
		"android.instances.remove": "Entfernen",
		"android.instances.removeDescription": "{name} entfernen",
		"android.instances.removeMessage": "Entferne diese Adresse und fordere die Löschung ihrer Anmeldung und ihres Webspeichers in jeder Engine an. Der Server bleibt unverändert.",
		"android.instances.removeTitle": "{name} entfernen?",
		"android.instances.saved": "Gespeicherte Instanzen",
		"android.instances.subtitle": "Verbinde dich über einen HTTPS-Tunnel mit deinem vorhandenen TwiCC-Server.",
		"android.instances.title": "TwiCC",
		"android.language.errors.changed": "Die App-Sprache hat sich geändert. Wähle die Sprache erneut aus.",
		"android.language.errors.invalidRevision": "Die Anfrage zur App-Sprache ist ungültig. Lade diese Seite neu und versuche es erneut.",
		"android.language.errors.revisionExhausted": "Die App-Sprache kann nicht geändert werden.",
		"android.language.errors.saveFailed": "Die App-Sprache konnte nicht gespeichert werden. Versuche es erneut.",
		"android.language.errors.staleDocument": "Lade diese Seite neu, bevor du die App-Sprache änderst.",
		"android.language.errors.unsupported": "Diese Sprache ist in der Android-App nicht verfügbar. Aktualisiere die App und versuche es erneut.",
		"android.language.errors.updateApp": "Aktualisiere die Android-App, um die Oberflächensprache zu synchronisieren.",
		"android.language.errors.updateServer": "Aktualisiere diesen TwiCC-Server, um die Oberflächensprache zu synchronisieren.",
		"android.push.channels.attention": "Fragen und Genehmigungen",
		"android.push.channels.finished": "Abgeschlossene Arbeit",
		"android.push.channels.peer": "Peer-Nachrichten und -Anfragen",
		"android.push.distributorLabel": "TwiCC-Benachrichtigungen",
		"android.push.errors.updateApp": "Android-Benachrichtigungen sind nicht verfügbar. Aktualisiere die Android-App und versuche es erneut.",
		"android.push.errors.updateServer": "Aktualisiere diesen TwiCC-Server, um detaillierte Android-Benachrichtigungen zu verwenden. Bis dahin zeigen Benachrichtigungen eine allgemeine Nachricht.",
		"android.push.extraUsageBody": "{sentence}\n{usage}",
		"android.push.finishedWithShells": "{finished} — {shells}",
		"android.push.genericBody": "Öffne TwiCC, um diese Benachrichtigung anzusehen.",
		"android.push.genericTitle": "TwiCC-Benachrichtigung",
		"android.push.peerBody": "„{title}“\n{preview}",
		"android.push.peerBodyWithProject": "{message}\nProjekt: {project}",
		"android.push.peerBodyWithSession": "{message}\nSitzung: {session}",
		"android.push.peerRequestBody": "{peer} möchte sich mit deiner Instanz koppeln.\nAdresse: {address}",
		"android.push.projectWithParent": "{parent} › {project}",
		"android.push.soundTitle": "TwiCC — {sound}",
		"android.push.titleWithInstance": "{title} · {instance}",
		"android.share.addInstanceFirst": "Füge zuerst eine TwiCC-Instanz hinzu.",
		"android.share.cancelled": "Teilen abgebrochen.",
		"android.share.chooserTitle": "Mit welchem TwiCC teilen?",
		"android.share.errors.unknownShare": "Diese geteilten Inhalte sind nicht mehr verfügbar.",
		"android.share.errors.updateApp": "Aktualisiere die TwiCC-App, um Dateien zu teilen.",
		"android.share.filesRejected": "{count} Datei konnte nicht geteilt werden. | {count} Dateien konnten nicht geteilt werden.",
		"android.share.interrupted": "Das Teilen wurde unterbrochen. Teile erneut.",
		"android.share.nothingToShare": "Nichts zu teilen.",
		"android.share.shareAgain": "Teile erneut.",
		"android.share.textFailed": "Der Text konnte nicht geteilt werden.",
		"android.share.updateServer": "Aktualisiere den TwiCC-Server, um Dateien zu teilen.",
		"android.speech.batteryAdvice": "Du kannst die Zeitachse anhören, ohne die Akkueinstellungen zu ändern. Android kann die Sprachausgabe im Hintergrund oder bei ausgeschaltetem Bildschirm verzögern oder unterbrechen. Erlaube TwiCC uneingeschränkte Akkunutzung, um das Anhören im Hintergrund zu verbessern. Du kannst dies später unter Android-Einstellungen → Apps → TwiCC → Akku ändern.\n\nFahre ohne Änderungen fort, um jetzt zu starten, oder öffne die Einstellungen und aktiviere danach das Anhören erneut.",
		"android.speech.batteryTitle": "Zeitachse anhören und Akku",
		"android.speech.channel": "Sprachausgabe der Zeitachse",
		"android.speech.continueWithoutChanges": "Ohne Änderungen fortfahren",
		"android.speech.errors.androidStopped": "Android hat die Sprachausgabe gestoppt. Starte sie erneut.",
		"android.speech.errors.audioEmpty": "TTS-Audio ist leer",
		"android.speech.errors.audioFormat": "Nicht unterstütztes Audioformat für Sprachausgabe",
		"android.speech.errors.audioRequest": "TTS-Anfrage fehlgeschlagen ({status})",
		"android.speech.errors.audioStorage": "Das Audio der Sprachausgabe konnte auf diesem Gerät nicht gespeichert werden",
		"android.speech.errors.batteryChoiceRequired": "Wähle im Akkudialog aus, wie du fortfahren möchtest.",
		"android.speech.errors.changeFailed": "Die Sprachausgabe konnte nicht geändert werden. Lade die Seite neu und versuche es erneut.",
		"android.speech.errors.cookieSupport": "Native Sprachausgabe benötigt eine WebView mit GET_COOKIE_INFO-Unterstützung. Aktualisiere Android System WebView.",
		"android.speech.errors.credentialsUnavailable": "Öffne diese Instanz erneut und starte die Sprachausgabe erneut.",
		"android.speech.errors.failed": "Sprachausgabe fehlgeschlagen",
		"android.speech.errors.generationFailed": "Spracherzeugung fehlgeschlagen",
		"android.speech.errors.instanceChanged": "Die aktive Instanz hat sich geändert.",
		"android.speech.errors.instanceClosed": "Die aktive Instanz wurde geschlossen. Starte die Sprachausgabe erneut, um fortzufahren.",
		"android.speech.errors.instanceRequired": "Öffne eine gespeicherte Instanz, bevor du die Sprachausgabe startest.",
		"android.speech.errors.interrupted": "Die Audiowiedergabe wurde unterbrochen.",
		"android.speech.errors.playbackChanged": "Die Sprachausgabe hat sich geändert. Versuche es erneut.",
		"android.speech.errors.playbackFailed": "Die Audiowiedergabe konnte nicht starten.",
		"android.speech.errors.retryPlayback": "TwiCC ist nicht erreichbar. Starte die Wiedergabe erneut.",
		"android.speech.errors.staleDocument": "Lade diese Seite neu und versuche die Sprachausgabe erneut.",
		"android.speech.errors.staleSession": "Diese Benachrichtigung gehört zu einer alten Sprachausgabe-Sitzung.",
		"android.speech.errors.stopping": "Die Sprachausgabe wird gestoppt. Warte einen Moment und versuche es erneut.",
		"android.speech.errors.updateRequired": "Sprachausgabe ist nicht verfügbar. Aktualisiere die Android-App und versuche es erneut.",
		"android.speech.errors.visibleRequired": "Öffne TwiCC, bevor du die Sprachausgabe startest.",
		"android.speech.notificationTitle": "{name} · Sprachausgabe",
		"android.speech.notificationsRequired": "Aktiviere Sprachausgabe-Benachrichtigungen, um im Hintergrund Überspringen und Alle stoppen zu verwenden. Starte danach die Sprachausgabe erneut.",
		"android.speech.openSettings": "Einstellungen öffnen",
		"android.speech.pauseTimeline": "Pause",
		"android.speech.preparing": "Vorbereitung",
		"android.speech.reading": "Wird vorgelesen",
		"android.speech.reconnecting": "Verbindung wird wiederhergestellt",
		"android.speech.recoveryAnnouncement": "Verbindung wiederhergestellt. Nachrichten aus der Unterbrechung werden nicht vorgelesen. Das automatische Vorlesen wird fortgesetzt.",
		"android.speech.resumeTimeline": "Fortsetzen",
		"android.speech.settingsTitle": "Einstellungen für Sprachausgabe erforderlich",
		"android.speech.skip": "Überspringen",
		"android.speech.stopAll": "Stoppen",
		"android.speech.stopping": "Wird gestoppt",
		"android.speech.timelinePaused": "Vorlesen der Zeitachse pausiert",
		"android.speech.waiting": "Warten",
		"backend.tts.adaptationStopped": "Die Anpassung des Textes wurde vor dem Ende gestoppt",
		"backend.tts.apiKeyRequired": "TWICC_OPENROUTER_API_KEY ist nicht gesetzt. Füge sie in {path} hinzu und starte TwiCC neu.",
		"backend.tts.audioCut": "Das Audio wurde vor dem Ende gestoppt",
		"backend.tts.audioExpired": "Das Audio ist vor der Wiedergabe abgelaufen",
		"backend.tts.audioGone": "Das Audio ist nicht mehr verfügbar",
		"backend.tts.authenticationExpired": "Die Authentifizierung ist abgelaufen. Öffne TwiCC und melde dich erneut an.",
		"backend.tts.catchupIncomplete": "Einige Nachrichten konnten nicht geladen werden. Aktiviere das Vorlesen der Zeitachse erneut.",
		"backend.tts.chooseMp3": "Die Ausgabe des Skripts sieht wie MP3 aus: Wähle MP3",
		"backend.tts.chooseWav": "Die Ausgabe des Skripts sieht wie WAV aus: Wähle WAV",
		"backend.tts.commandMissing": "Diese Skriptkonfiguration hat keinen Befehl",
		"backend.tts.configMatches": "'config_id' muss gleich 'script_id' sein",
		"backend.tts.configNotSaved": "Diese Konfiguration ist noch nicht gespeichert: Versuche es erneut",
		"backend.tts.configNotValidated": "Diese Skriptkonfiguration ist nicht validiert: Teste sie in den Einstellungen erneut",
		"backend.tts.configurationUnavailable": "Die Sprachausgabe ist nicht verfügbar. Prüfe die aktive Konfiguration.",
		"backend.tts.failed": "Sprachausgabe fehlgeschlagen",
		"backend.tts.fieldString": "'{field}' muss ein String sein",
		"backend.tts.flacUnsupported": "Die Ausgabe des Skripts sieht wie FLAC-Audio aus, das TwiCC nicht abspielt",
		"backend.tts.formatChoices": "'response_format' muss einer der folgenden Werte sein: {choices}",
		"backend.tts.invalidCommand": "Die Sprachausgabe konnte nicht gestartet werden. Lade die Seite neu und versuche es erneut.",
		"backend.tts.modelRequired": "'model' muss ein nicht leerer String sein",
		"backend.tts.mp4Unsupported": "Die Ausgabe des Skripts sieht wie MP4-Audio aus, das TwiCC nicht abspielt",
		"backend.tts.noAudio": "Das Skript hat kein Audio geliefert",
		"backend.tts.notMp3": "Die Ausgabe des Skripts ist kein MP3",
		"backend.tts.notWav": "Die Ausgabe des Skripts ist kein WAV",
		"backend.tts.nothingToRead": "In diesem Text gibt es nichts vorzulesen",
		"backend.tts.oggUnsupported": "Die Ausgabe des Skripts sieht wie Ogg-Audio aus, das TwiCC nicht abspielt",
		"backend.tts.openrouterStatus": "OpenRouter hat HTTP {status} zurückgegeben",
		"backend.tts.openrouterTimeout": "OpenRouter hat nicht rechtzeitig geantwortet",
		"backend.tts.openrouterUnreachable": "OpenRouter war nicht erreichbar",
		"backend.tts.originChoices": "'origin' muss einer der folgenden Werte sein: {choices}",
		"backend.tts.partFormatChanged": "Das Audioformat hat sich zwischen zwei Teilen des Textes geändert",
		"backend.tts.pcmRateRequired": "Diese Skriptkonfiguration benötigt für PCM eine Abtastrate",
		"backend.tts.provider400Hint": "Der Anbieter hat 400 zurückgegeben. Prüfe Modell, Stimme, Format und Textlänge.",
		"backend.tts.scopeUnavailable": "Das Vorlesen der Zeitachse wurde gestoppt. Wähle eine andere Zeitachse.",
		"backend.tts.scriptAudioLarge": "Das Audio des Skripts ist zu groß",
		"backend.tts.scriptExit": "Das Skript ist fehlgeschlagen (Exit-Status {status})",
		"backend.tts.scriptId": "'script_id' muss ein nicht leerer String sein",
		"backend.tts.scriptMissing": "Diese Skriptkonfiguration existiert nicht",
		"backend.tts.scriptOutputPath": "Die Ausgabe des Skripts ist kein einzelner absoluter Pfad",
		"backend.tts.scriptPathReused": "Das Skript hat zweimal denselben Pfad zurückgegeben",
		"backend.tts.scriptSignal": "Das Skript wurde durch das Signal {signal} gestoppt",
		"backend.tts.scriptStalled": "Das Skript hat kein Audio mehr gesendet",
		"backend.tts.scriptStart": "Das Skript konnte nicht gestartet werden",
		"backend.tts.scriptUnreadable": "Die Skriptdatei kann nicht gelesen werden",
		"backend.tts.sessionLost": "Die Sprachausgabe wurde gestoppt. Starte die Wiedergabe oder aktiviere das Vorlesen der Zeitachse erneut.",
		"backend.tts.speedNumber": "'speed' muss eine endliche positive Zahl sein",
		"backend.tts.stopped": "Sprachausgabe gestoppt",
		"backend.tts.summaryChanged": "Die gespeicherte Zusammenfassung hat sich geändert. Aktualisiere sie vor dem Vorlesen.",
		"backend.tts.summaryFingerprint": "'summary_result_hash' muss der Fingerabdruck des gespeicherten Ergebnisses sein",
		"backend.tts.summaryGone": "Die Zusammenfassung ist nicht mehr verfügbar",
		"backend.tts.summaryHandle": "'summary_id' muss ein nicht leerer Handle sein",
		"backend.tts.summaryHashRequiresSaved": "'summary_result_hash' erfordert 'saved_summary_id'",
		"backend.tts.summaryReference": "Eine Zusammenfassung benötigt genau eine Referenz, ohne Text und ohne Konfigurationstest",
		"backend.tts.summarySavedGone": "Die gespeicherte Zusammenfassung ist nicht mehr verfügbar",
		"backend.tts.summarySavedId": "'saved_summary_id' muss eine positive Ganzzahl sein",
		"backend.tts.summaryStopped": "Die Zusammenfassung wurde vor dem Ende gestoppt",
		"backend.tts.textRequired": "'text' muss ein nicht leerer String sein",
		"backend.tts.textTooLong": "Der Text ist zu lang zum Senden",
		"backend.tts.wav16bit": "Das WAV des Skripts ist kein 16-Bit-PCM",
		"backend.tts.wavFormat": "Das WAV des Skripts hat eine nicht unterstützte Abtastrate oder Kanalanzahl",
		"common.actions.cancel": "Abbrechen",
		"common.actions.ok": "OK",
		"common.actions.retry": "Erneut versuchen",
		"common.actions.save": "Speichern",
		"common.android.errors.actionFailed": "Diese Aktion konnte nicht abgeschlossen werden. Lade die Seite neu und versuche es erneut.",
		"common.android.errors.closed": "Die Verbindung zur Android-App wurde geschlossen. Lade die Seite neu und versuche es erneut.",
		"common.android.errors.invalidNotification": "Ungültiges Benachrichtigungsziel.",
		"common.android.errors.speechPreparing": "Die Sprachausgabe wird vorbereitet. Versuche es gleich noch einmal.",
		"common.android.errors.tooLarge": "Diese Aktion enthält zu viele Daten. Wähle weniger aus.",
		"common.android.errors.unreachable": "Die Android-App konnte nicht erreicht werden. Lade die Seite neu und versuche es erneut.",
		"common.labels.unknown": "Unbekannt",
		"common.sessionCount": "{count} Sitzung | {count} Sitzungen",
		"composer.status.startingProvider": "{provider}-Prozess wird gestartet...",
		"navigation.android.active": "Aktiv",
		"navigation.android.browser": "Im Browser öffnen",
		"navigation.android.copyUrl": "Aktuelle URL kopieren",
		"navigation.android.forceRefresh": "Seite neu laden (ohne Cache)",
		"navigation.android.manage": "Instanzen verwalten",
		"navigation.android.menu": "Menü der Android-App",
		"navigation.android.refresh": "Aktualisieren",
		"navigation.android.refreshHint": "Lädt diese Seite neu und umgeht ihren Ressourcen-Cache. Deine Anmeldung und deine Einstellungen bleiben gespeichert. Nicht gespeicherter Text kann verloren gehen.",
		"navigation.android.refreshQuestion": "Neu laden erzwingen?",
		"navigation.android.reload": "Seite neu laden",
		"navigation.android.serverHome": "Server-Startseite",
		"navigation.android.unsupportedState": "Nicht unterstützter Zustand der Android-App.",
		"navigation.android.urlCopied": "URL kopiert",
		"peer.toast.unnamedInstance": "Eine Instanz",
		"project.projectless.sessions": "Sitzungen ohne Projekt",
		"session.notifications.activityTimeout": "{provider} gestoppt: seit 3 Stunden keine Aktivität",
		"session.notifications.agentStoppedBeforeAck": "Der Agent wurde gestoppt, bevor er den Empfang deiner Nachricht bestätigt hat.",
		"session.notifications.approval": "🖐️ {provider} braucht deine Genehmigung",
		"session.notifications.attention": "{provider} braucht deine Aufmerksamkeit",
		"session.notifications.body": "Projekt: {project}\nSitzung: {session}",
		"session.notifications.creditsRemaining": "{count} Guthabeneinheit übrig. | {count} Guthabeneinheiten übrig.",
		"session.notifications.creditsUsed": "{used} Guthabeneinheit verbraucht. | {used} Guthabeneinheiten verbraucht.",
		"session.notifications.creditsUsedOf": "{used} von {limit} Guthabeneinheit verbraucht. | {used} von {limit} Guthabeneinheiten verbraucht.",
		"session.notifications.enabledLabel": "Benachrichtigungen an",
		"session.notifications.errors.update": "Sitzungsbenachrichtigungen konnten nicht aktualisiert werden",
		"session.notifications.extraUsageSentence": "{provider} greift derzeit auf dein Zusatznutzungs-Guthaben zurück, das zusätzlich zu deinem Tarif abgerechnet wird.",
		"session.notifications.extraUsageTitle": "{provider} – Zusatznutzung gestartet",
		"session.notifications.finished": "{provider} hat die Arbeit beendet",
		"session.notifications.instance": "eine Instanz",
		"session.notifications.invalidTitle": "Ungültiger Titel",
		"session.notifications.invalidTitleDetail": "Ungültiger Sitzungstitel: {error}",
		"session.notifications.invalidTitleUnknown": "Ungültiger Sitzungstitel: Unbekannter Fehler",
		"session.notifications.moneyUsed": "{used} {currency} verbraucht.",
		"session.notifications.moneyUsedOf": "{used} von {limit} {currency} verbraucht.",
		"session.notifications.mute": "Stummschalten",
		"session.notifications.muteTooltip": "Benachrichtigungen an – klicken, um die Benachrichtigung „Arbeit beendet“ stummzuschalten und diese Sitzung nicht mehr als ungelesen anzuzeigen",
		"session.notifications.mutedLabel": "Stummgeschaltet",
		"session.notifications.notConnected": "Nicht verbunden",
		"session.notifications.peerAccepted": "„{peer}“ hat deine Peer-Anfrage akzeptiert",
		"session.notifications.peerDelivered": "Deine Nachricht{title} an „{peer}“ wurde zugestellt",
		"session.notifications.peerDone": "„{peer}“ hat deine Nachricht{title} als erledigt markiert",
		"session.notifications.peerMessage": "Nachricht von {peer}",
		"session.notifications.peerRefused": "Deine Nachricht{title} an „{peer}“ wurde abgelehnt",
		"session.notifications.peerReply": "Antwort von {peer}",
		"session.notifications.peerRequest": "Peer-Anfrage",
		"session.notifications.peerRequestFrom": "Peer-Anfrage von {peer}",
		"session.notifications.peerVerification": "„{peer}“ hat deine Anfrage akzeptiert – schließe die Code-Verifizierung ab, um sie zu aktivieren",
		"session.notifications.providerDisabled": "Senden an {provider} nicht möglich: Der Anbieter ist deaktiviert. Aktiviere ihn unter Einstellungen → Anbieter.",
		"session.notifications.question": "🖐️ {provider} hat eine Frage an dich",
		"session.notifications.settingsInvalid": "Ein Einstellungswert ist ungültig.",
		"session.notifications.shells": "{count} Shell läuft noch im Hintergrund | {count} Shells laufen noch im Hintergrund",
		"session.notifications.startTimeout": "{provider} gestoppt: Start innerhalb von 1 Minute fehlgeschlagen",
		"session.notifications.terminated": "{provider} wegen eines Fehlers beendet",
		"session.notifications.turnFinished": "{provider} hat seinen Durchgang beendet",
		"session.notifications.unknownError": "Unbekannter Fehler",
		"session.notifications.unmuteTooltip": "Stummgeschaltet – klicken, um die Benachrichtigung „Arbeit beendet“ und die Markierung als ungelesen wiederherzustellen",
		"session.notifications.updateAvailable": "TwiCC v{version} ist verfügbar",
		"session.notifications.viewChanges": "Änderungen anzeigen",
		"session.speech.errors.cut": "Das Audio wurde vor dem Ende gestoppt",
		"session.speech.errors.gone": "Das Audio ist nicht mehr verfügbar",
		"session.speech.errors.identityRequired": "Eine Zusammenfassungs-Identität ist erforderlich",
		"session.speech.errors.initializing": "Native Sprachausgabe wird initialisiert. Versuche es erneut.",
		"session.speech.errors.nativeUnavailable": "Native Sprachausgabe ist nicht verfügbar. Öffne diese Seite erneut.",
		"session.speech.errors.noConfig": "Keine aktive Sprachausgabe-Konfiguration",
		"session.speech.errors.refused": "Der Browser hat die Wiedergabe des Audios abgelehnt",
		"session.speech.errors.requestFailed": "Anfrage fehlgeschlagen ({status})",
		"session.speech.errors.startFailed": "Die Sprachausgabe konnte nicht gestartet werden. Lade die Seite neu und versuche es erneut.",
		"session.speech.errors.summaryGone": "Die Zusammenfassung ist nicht mehr verfügbar",
		"session.speech.errors.unavailable": "Die Sprachausgabe ist nicht verfügbar. Lade die Seite neu und versuche es erneut.",
		"session.speech.errors.unreachable": "TwiCC ist nicht erreichbar",
		"settings.general.language.label": "Sprache",
		"settings.notifications.sounds.beep": "Beep",
		"settings.notifications.sounds.bloop": "Bloop",
		"settings.notifications.sounds.chime": "Glockenspiel",
		"settings.notifications.sounds.knock": "Klopfen",
		"settings.notifications.sounds.ping": "Ping",
		"settings.notifications.sounds.pop": "Pop",
		"settings.notifications.sounds.ripple": "Wellen",
		"settings.notifications.sounds.signal": "Signal",
		"settings.notifications.sounds.sweep": "Sweep",
		"settings.notifications.sounds.tink": "Tink",
		"settings.notifications.targets.extraUsage": "Zusatznutzung",
		"workspace.projectCount": "{count} Projekt | {count} Projekte"
	};
})), xh = /* @__PURE__ */ c({ default: () => yh }), Sh = o((() => {
	bh();
})), Ch = /* @__PURE__ */ s(((e, t) => {
	(function(n, r) {
		typeof e == "object" && t !== void 0 ? t.exports = r() : typeof define == "function" && define.amd ? define(r) : (n = typeof globalThis < "u" ? globalThis : n || self).dayjs = r();
	})(e, (function() {
		var e = 1e3, t = 6e4, n = 36e5, r = "millisecond", i = "second", a = "minute", o = "hour", s = "day", c = "week", l = "month", u = "quarter", d = "year", f = "date", p = "Invalid Date", m = /^(\d{4})[-/]?(\d{1,2})?[-/]?(\d{0,2})[Tt\s]*(\d{1,2})?:?(\d{1,2})?:?(\d{1,2})?[.:]?(\d+)?$/, h = /\[([^\]]+)]|YYYY|YY|M{1,4}|D{1,2}|d{1,4}|H{1,2}|h{1,2}|a|A|m{1,2}|s{1,2}|Z{1,2}|SSS/g, g = {
			name: "en",
			weekdays: "Sunday_Monday_Tuesday_Wednesday_Thursday_Friday_Saturday".split("_"),
			months: "January_February_March_April_May_June_July_August_September_October_November_December".split("_"),
			ordinal: function(e) {
				var t = [
					"th",
					"st",
					"nd",
					"rd"
				], n = e % 100;
				return "[" + e + (t[(n - 20) % 10] || t[n] || t[0]) + "]";
			}
		}, _ = function(e, t, n) {
			var r = String(e);
			return !r || r.length >= t ? e : "" + Array(t + 1 - r.length).join(n) + e;
		}, v = {
			s: _,
			z: function(e) {
				var t = -e.utcOffset(), n = Math.abs(t), r = Math.floor(n / 60), i = n % 60;
				return (t <= 0 ? "+" : "-") + _(r, 2, "0") + ":" + _(i, 2, "0");
			},
			m: function e(t, n) {
				if (t.date() < n.date()) return -e(n, t);
				var r = 12 * (n.year() - t.year()) + (n.month() - t.month()), i = t.clone().add(r, l), a = n - i < 0, o = t.clone().add(r + (a ? -1 : 1), l);
				return +(-(r + (n - i) / (a ? i - o : o - i)) || 0);
			},
			a: function(e) {
				return e < 0 ? Math.ceil(e) || 0 : Math.floor(e);
			},
			p: function(e) {
				return {
					M: l,
					y: d,
					w: c,
					d: s,
					D: f,
					h: o,
					m: a,
					s: i,
					ms: r,
					Q: u
				}[e] || String(e || "").toLowerCase().replace(/s$/, "");
			},
			u: function(e) {
				return e === void 0;
			}
		}, y = "en", b = {};
		b[y] = g;
		var x = "$isDayjsObject", S = function(e) {
			return e instanceof E || !(!e || !e[x]);
		}, C = function e(t, n, r) {
			var i;
			if (!t) return y;
			if (typeof t == "string") {
				var a = t.toLowerCase();
				b[a] && (i = a), n && (b[a] = n, i = a);
				var o = t.split("-");
				if (!i && o.length > 1) return e(o[0]);
			} else {
				var s = t.name;
				b[s] = t, i = s;
			}
			return !r && i && (y = i), i || !r && y;
		}, w = function(e, t) {
			if (S(e)) return e.clone();
			var n = typeof t == "object" ? t : {};
			return n.date = e, n.args = arguments, new E(n);
		}, T = v;
		T.l = C, T.i = S, T.w = function(e, t) {
			return w(e, {
				locale: t.$L,
				utc: t.$u,
				x: t.$x,
				$offset: t.$offset
			});
		};
		var E = function() {
			function g(e) {
				this.$L = C(e.locale, null, !0), this.parse(e), this.$x = this.$x || e.x || {}, this[x] = !0;
			}
			var _ = g.prototype;
			return _.parse = function(e) {
				this.$d = function(e) {
					var t = e.date, n = e.utc;
					if (t === null) return /* @__PURE__ */ new Date(NaN);
					if (T.u(t)) return /* @__PURE__ */ new Date();
					if (t instanceof Date) return new Date(t);
					if (typeof t == "string" && !/Z$/i.test(t)) {
						var r = t.match(m);
						if (r) {
							var i = r[2] - 1 || 0, a = (r[7] || "0").substring(0, 3);
							return n ? new Date(Date.UTC(r[1], i, r[3] || 1, r[4] || 0, r[5] || 0, r[6] || 0, a)) : new Date(r[1], i, r[3] || 1, r[4] || 0, r[5] || 0, r[6] || 0, a);
						}
					}
					return new Date(t);
				}(e), this.init();
			}, _.init = function() {
				var e = this.$d;
				this.$y = e.getFullYear(), this.$M = e.getMonth(), this.$D = e.getDate(), this.$W = e.getDay(), this.$H = e.getHours(), this.$m = e.getMinutes(), this.$s = e.getSeconds(), this.$ms = e.getMilliseconds();
			}, _.$utils = function() {
				return T;
			}, _.isValid = function() {
				return this.$d.toString() !== p;
			}, _.isSame = function(e, t) {
				var n = w(e);
				return this.startOf(t) <= n && n <= this.endOf(t);
			}, _.isAfter = function(e, t) {
				return w(e) < this.startOf(t);
			}, _.isBefore = function(e, t) {
				return this.endOf(t) < w(e);
			}, _.$g = function(e, t, n) {
				return T.u(e) ? this[t] : this.set(n, e);
			}, _.unix = function() {
				return Math.floor(this.valueOf() / 1e3);
			}, _.valueOf = function() {
				return this.$d.getTime();
			}, _.startOf = function(e, t) {
				var n = this, r = !!T.u(t) || t, u = T.p(e), p = function(e, t) {
					var i = T.w(n.$u ? Date.UTC(n.$y, t, e) : new Date(n.$y, t, e), n);
					return r ? i : i.endOf(s);
				}, m = function(e, t) {
					return T.w(n.toDate()[e].apply(n.toDate("s"), (r ? [
						0,
						0,
						0,
						0
					] : [
						23,
						59,
						59,
						999
					]).slice(t)), n);
				}, h = this.$W, g = this.$M, _ = this.$D, v = "set" + (this.$u ? "UTC" : "");
				switch (u) {
					case d: return r ? p(1, 0) : p(31, 11);
					case l: return r ? p(1, g) : p(0, g + 1);
					case c:
						var y = this.$locale().weekStart || 0, b = (h < y ? h + 7 : h) - y;
						return p(r ? _ - b : _ + (6 - b), g);
					case s:
					case f: return m(v + "Hours", 0);
					case o: return m(v + "Minutes", 1);
					case a: return m(v + "Seconds", 2);
					case i: return m(v + "Milliseconds", 3);
					default: return this.clone();
				}
			}, _.endOf = function(e) {
				return this.startOf(e, !1);
			}, _.$set = function(e, t) {
				var n, c = T.p(e), u = "set" + (this.$u ? "UTC" : ""), p = (n = {}, n[s] = u + "Date", n[f] = u + "Date", n[l] = u + "Month", n[d] = u + "FullYear", n[o] = u + "Hours", n[a] = u + "Minutes", n[i] = u + "Seconds", n[r] = u + "Milliseconds", n)[c], m = c === s ? this.$D + (t - this.$W) : t;
				if (c === l || c === d) {
					var h = this.clone().set(f, 1);
					h.$d[p](m), h.init(), this.$d = h.set(f, Math.min(this.$D, h.daysInMonth())).$d;
				} else p && this.$d[p](m);
				return this.init(), this;
			}, _.set = function(e, t) {
				return this.clone().$set(e, t);
			}, _.get = function(e) {
				return this[T.p(e)]();
			}, _.add = function(r, u) {
				var f, p = this;
				r = Number(r);
				var m = T.p(u), h = function(e) {
					var t = w(p);
					return T.w(t.date(t.date() + Math.round(e * r)), p);
				};
				if (m === l) return this.set(l, this.$M + r);
				if (m === d) return this.set(d, this.$y + r);
				if (m === s) return h(1);
				if (m === c) return h(7);
				var g = (f = {}, f[a] = t, f[o] = n, f[i] = e, f)[m] || 1, _ = this.$d.getTime() + r * g;
				return T.w(_, this);
			}, _.subtract = function(e, t) {
				return this.add(-1 * e, t);
			}, _.format = function(e) {
				var t = this, n = this.$locale();
				if (!this.isValid()) return n.invalidDate || p;
				var r = e || "YYYY-MM-DDTHH:mm:ssZ", i = T.z(this), a = this.$H, o = this.$m, s = this.$M, c = n.weekdays, l = n.months, u = n.meridiem, d = function(e, n, i, a) {
					return e && (e[n] || e(t, r)) || i[n].slice(0, a);
				}, f = function(e) {
					return T.s(a % 12 || 12, e, "0");
				}, m = u || function(e, t, n) {
					var r = e < 12 ? "AM" : "PM";
					return n ? r.toLowerCase() : r;
				};
				return r.replace(h, (function(e, r) {
					return r || function(e) {
						switch (e) {
							case "YY": return String(t.$y).slice(-2);
							case "YYYY": return T.s(t.$y, 4, "0");
							case "M": return s + 1;
							case "MM": return T.s(s + 1, 2, "0");
							case "MMM": return d(n.monthsShort, s, l, 3);
							case "MMMM": return d(l, s);
							case "D": return t.$D;
							case "DD": return T.s(t.$D, 2, "0");
							case "d": return String(t.$W);
							case "dd": return d(n.weekdaysMin, t.$W, c, 2);
							case "ddd": return d(n.weekdaysShort, t.$W, c, 3);
							case "dddd": return c[t.$W];
							case "H": return String(a);
							case "HH": return T.s(a, 2, "0");
							case "h": return f(1);
							case "hh": return f(2);
							case "a": return m(a, o, !0);
							case "A": return m(a, o, !1);
							case "m": return String(o);
							case "mm": return T.s(o, 2, "0");
							case "s": return String(t.$s);
							case "ss": return T.s(t.$s, 2, "0");
							case "SSS": return T.s(t.$ms, 3, "0");
							case "Z": return i;
						}
						return null;
					}(e) || i.replace(":", "");
				}));
			}, _.utcOffset = function() {
				return 15 * -Math.round(this.$d.getTimezoneOffset() / 15);
			}, _.diff = function(r, f, p) {
				var m, h = this, g = T.p(f), _ = w(r), v = (_.utcOffset() - this.utcOffset()) * t, y = this - _, b = function() {
					return T.m(h, _);
				};
				switch (g) {
					case d:
						m = b() / 12;
						break;
					case l:
						m = b();
						break;
					case u:
						m = b() / 3;
						break;
					case c:
						m = (y - v) / 6048e5;
						break;
					case s:
						m = (y - v) / 864e5;
						break;
					case o:
						m = y / n;
						break;
					case a:
						m = y / t;
						break;
					case i:
						m = y / e;
						break;
					default: m = y;
				}
				return p ? m : T.a(m);
			}, _.daysInMonth = function() {
				return this.endOf(l).$D;
			}, _.$locale = function() {
				return b[this.$L];
			}, _.locale = function(e, t) {
				if (!e) return this.$L;
				var n = this.clone(), r = C(e, t, !0);
				return r && (n.$L = r), n;
			}, _.clone = function() {
				return T.w(this.$d, this);
			}, _.toDate = function() {
				return new Date(this.valueOf());
			}, _.toJSON = function() {
				return this.isValid() ? this.toISOString() : null;
			}, _.toISOString = function() {
				return this.$d.toISOString();
			}, _.toString = function() {
				return this.$d.toUTCString();
			}, g;
		}(), D = E.prototype;
		return w.prototype = D, [
			["$ms", r],
			["$s", i],
			["$m", a],
			["$H", o],
			["$W", s],
			["$M", l],
			["$y", d],
			["$D", f]
		].forEach((function(e) {
			D[e[1]] = function(t) {
				return this.$g(t, e[0], e[1]);
			};
		})), w.extend = function(e, t) {
			return e.$i || (e(t, E, w), e.$i = !0), w;
		}, w.locale = C, w.isDayjs = S, w.unix = function(e) {
			return w(1e3 * e);
		}, w.en = b[y], w.Ls = b, w.p = {}, w;
	}));
})), wh = /* @__PURE__ */ s(((e, t) => {
	(function(n, r) {
		typeof e == "object" && t !== void 0 ? t.exports = r(Ch()) : typeof define == "function" && define.amd ? define(["dayjs"], r) : (n = typeof globalThis < "u" ? globalThis : n || self).dayjs_locale_de = r(n.dayjs);
	})(e, (function(e) {
		function t(e) {
			return e && typeof e == "object" && "default" in e ? e : { default: e };
		}
		var n = t(e), r = {
			s: "ein paar Sekunden",
			m: ["eine Minute", "einer Minute"],
			mm: "%d Minuten",
			h: ["eine Stunde", "einer Stunde"],
			hh: "%d Stunden",
			d: ["ein Tag", "einem Tag"],
			dd: ["%d Tage", "%d Tagen"],
			M: ["ein Monat", "einem Monat"],
			MM: ["%d Monate", "%d Monaten"],
			y: ["ein Jahr", "einem Jahr"],
			yy: ["%d Jahre", "%d Jahren"]
		};
		function i(e, t, n) {
			var i = r[n];
			return Array.isArray(i) && (i = i[+!t]), i.replace("%d", e);
		}
		var a = {
			name: "de",
			weekdays: "Sonntag_Montag_Dienstag_Mittwoch_Donnerstag_Freitag_Samstag".split("_"),
			weekdaysShort: "So._Mo._Di._Mi._Do._Fr._Sa.".split("_"),
			weekdaysMin: "So_Mo_Di_Mi_Do_Fr_Sa".split("_"),
			months: "Januar_Februar_März_April_Mai_Juni_Juli_August_September_Oktober_November_Dezember".split("_"),
			monthsShort: "Jan._Feb._März_Apr._Mai_Juni_Juli_Aug._Sept._Okt._Nov._Dez.".split("_"),
			ordinal: function(e) {
				return e + ".";
			},
			weekStart: 1,
			yearStart: 4,
			formats: {
				LTS: "HH:mm:ss",
				LT: "HH:mm",
				L: "DD.MM.YYYY",
				LL: "D. MMMM YYYY",
				LLL: "D. MMMM YYYY HH:mm",
				LLLL: "dddd, D. MMMM YYYY HH:mm"
			},
			relativeTime: {
				future: "in %s",
				past: "vor %s",
				s: i,
				m: i,
				mm: i,
				h: i,
				hh: i,
				d: i,
				dd: i,
				M: i,
				MM: i,
				y: i,
				yy: i
			}
		};
		return n.default.locale(a, null, !0), a;
	}));
}));
//#endregion
//#region node_modules/@shoelace-style/localize/dist/index.js
function Th(...e) {
	e.map((e) => {
		let t = e.$code.toLowerCase();
		Oh.has(t) ? Oh.set(t, Object.assign(Object.assign({}, Oh.get(t)), e)) : Oh.set(t, e), kh || (kh = e);
	}), Eh();
}
function Eh() {
	Mh && (Ah = document.documentElement.dir || "ltr", jh = document.documentElement.lang || navigator.language), [...Dh.keys()].map((e) => {
		typeof e.requestUpdate == "function" && e.requestUpdate();
	});
}
var Dh, Oh, kh, Ah, jh, Mh, Nh = o((() => {
	if (Dh = /* @__PURE__ */ new Set(), Oh = /* @__PURE__ */ new Map(), Mh = typeof MutationObserver < "u" && typeof document < "u" && document.documentElement !== void 0, Mh) {
		let e = new MutationObserver(Eh);
		document.documentElement.dir, document.documentElement.lang || navigator.language, e.observe(document.documentElement, {
			attributes: !0,
			attributeFilter: ["dir", "lang"]
		});
	}
})), Ph, Fh, Ih = o((() => {
	Nh(), Ph = {
		$code: "en",
		$name: "English",
		$dir: "ltr",
		carousel: "Carousel",
		clearEntry: "Clear entry",
		close: "Close",
		copied: "Copied",
		copy: "Copy",
		currentValue: "Current value",
		dropFileHere: "Drop file here or click to browse",
		decrement: "Decrement",
		dropFilesHere: "Drop files here or click to browse",
		error: "Error",
		goToSlide: (e, t) => `Go to slide ${e} of ${t}`,
		hidePassword: "Hide password",
		increment: "Increment",
		loading: "Loading",
		nextSlide: "Next slide",
		numOptionsSelected: (e) => e === 0 ? "No options selected" : e === 1 ? "1 option selected" : `${e} options selected`,
		pauseAnimation: "Pause animation",
		playAnimation: "Play animation",
		previousSlide: "Previous slide",
		progress: "Progress",
		remove: "Remove",
		resize: "Resize",
		scrollableRegion: "Scrollable region",
		scrollToEnd: "Scroll to end",
		scrollToStart: "Scroll to start",
		selectAColorFromTheScreen: "Select a color from the screen",
		showPassword: "Show password",
		slideNum: (e) => `Slide ${e}`,
		toggleColorFormat: "Toggle color format",
		zoomIn: "Zoom in",
		zoomOut: "Zoom out"
	}, Th(Ph), Fh = Ph;
})), Lh = o((() => {
	Ih(), Nh(), Th(Fh);
})), Rh, zh, Bh = o((() => {
	Lh(), Rh = {
		$code: "de",
		$name: "Deutsch",
		$dir: "ltr",
		carousel: "Karussell",
		clearEntry: "Eingabe löschen",
		close: "Schließen",
		copied: "Kopiert",
		copy: "Kopieren",
		currentValue: "Aktueller Wert",
		decrement: "Verringern",
		dropFileHere: "Datei hier ablegen oder zum Durchsuchen klicken",
		dropFilesHere: "Dateien hier ablegen oder zum Durchsuchen klicken",
		error: "Fehler",
		goToSlide: (e, t) => `Zu Folie ${e} von ${t} gehen`,
		hidePassword: "Passwort verbergen",
		increment: "Erhöhen",
		loading: "Wird geladen",
		nextSlide: "Nächste Folie",
		numOptionsSelected: (e) => e === 0 ? "Keine Optionen ausgewählt" : e === 1 ? "1 Option ausgewählt" : `${e} Optionen ausgew\xE4hlt`,
		pauseAnimation: "Animation pausieren",
		playAnimation: "Animation abspielen",
		previousSlide: "Vorherige Folie",
		progress: "Fortschritt",
		remove: "Entfernen",
		resize: "Größe ändern",
		scrollableRegion: "Scrollbarer Bereich",
		scrollToEnd: "Zum Ende scrollen",
		scrollToStart: "Zum Anfang scrollen",
		selectAColorFromTheScreen: "Farbe vom Bildschirm auswählen",
		showPassword: "Passwort anzeigen",
		slideNum: (e) => `Folie ${e}`,
		toggleColorFormat: "Farbformat wechseln",
		zoomIn: "Hineinzoomen",
		zoomOut: "Herauszoomen"
	}, Th(Rh), zh = Rh;
})), Vh = /* @__PURE__ */ c({ default: () => zh }), Hh = o((() => {
	Bh(), Lh(), Ih();
})), Uh, Wh = o((() => {
	Uh = {
		"android.browser.errors.applicationUnavailable": "Ninguna aplicación puede abrir este enlace.",
		"android.browser.errors.browserUnavailable": "No hay ningún navegador disponible para abrir este enlace.",
		"android.browser.errors.certificate": "No se pudo verificar el certificado HTTPS. Comprueba el certificado del túnel y la fecha del teléfono.",
		"android.browser.errors.engineStart": "{engine} no pudo iniciarse. Comprueba la instalación del motor y vuelve a abrir TwiCC.",
		"android.browser.errors.httpStatus": "El servidor devolvió HTTP {status}. Comprueba el túnel o el servidor y reintenta.",
		"android.browser.errors.instanceRemoved": "Esta instancia ya no está guardada.",
		"android.browser.errors.linkUnsupported": "Este tipo de enlace no es compatible.",
		"android.browser.errors.pageBlocked": "Esta página no se puede abrir dentro de TwiCC. Reintenta para volver a tu servidor.",
		"android.browser.errors.rendererStopped": "La página se detuvo inesperadamente. Reintenta para volver a abrir TwiCC.",
		"android.browser.errors.sessionClosed": "La sesión del navegador está cerrada.",
		"android.browser.errors.unreachable": "No se puede acceder a {name}. Comprueba tu conexión y el túnel HTTPS y reintenta.",
		"android.browser.errors.webviewProfiles": "Actualiza Android System WebView o Chrome para usar instancias separadas.",
		"android.browser.menuDescription": "Menú de la aplicación Android para {name}",
		"android.browser.version": "TwiCC {version} · {engine}",
		"android.downloads.browserRequired": "Esta descarga necesita un navegador. Abre la página en tu navegador para guardar exportaciones blob o data.",
		"android.downloads.errors.failed": "La descarga falló. Comprueba tu conexión y reintenta.",
		"android.downloads.errors.saveUnavailable": "No se puede guardar esta descarga. Intenta abrir la página en tu navegador.",
		"android.downloads.errors.startFailed": "La descarga no pudo iniciarse. Intenta abrir esta página en tu navegador.",
		"android.downloads.saved": "{filename} se guardó en Descargas.",
		"android.downloads.saving": "Guardando {filename} en Descargas…",
		"android.downloads.started": "Descarga iniciada. Revisa la notificación de descargas de Android.",
		"android.files.errors.folderUnsupported": "No se pueden subir carpetas. Selecciona archivos individuales.",
		"android.files.errors.pickerUnavailable": "No hay ningún selector de archivos disponible.",
		"android.files.errors.readFailed": "No se pudieron leer los archivos seleccionados. Reintenta.",
		"android.instances.add": "Añadir instancia",
		"android.instances.addressHint": "Solo HTTPS. Una dirección nueva requiere iniciar sesión de nuevo.",
		"android.instances.addressLabel": "Dirección del servidor",
		"android.instances.editDescription": "Editar {name}",
		"android.instances.editTitle": "Editar instancia",
		"android.instances.emptyBody": "Añade la dirección de tu servidor TwiCC para empezar.",
		"android.instances.emptyTitle": "Aún no hay instancias",
		"android.instances.errors.duplicate": "Esta dirección de servidor ya está guardada.",
		"android.instances.errors.httpsRequired": "Usa una dirección HTTPS, como https://twicc.example.com.",
		"android.instances.errors.invalidAddress": "Introduce una dirección HTTPS válida.",
		"android.instances.errors.invalidPort": "Introduce un número de puerto válido.",
		"android.instances.errors.originRequired": "Usa la dirección del servidor sin credenciales, consulta ni fragmento.",
		"android.instances.errors.rootRequired": "Usa la dirección raíz del servidor, sin ruta de página.",
		"android.instances.lastUsed": "Última utilizada",
		"android.instances.nameLabel": "Nombre (opcional)",
		"android.instances.openDescription": "Abrir {name}, {address}",
		"android.instances.remove": "Quitar",
		"android.instances.removeDescription": "Quitar {name}",
		"android.instances.removeMessage": "Quita esta dirección y solicita eliminar su inicio de sesión y almacenamiento web en cada motor. El servidor no cambia.",
		"android.instances.removeTitle": "¿Quitar {name}?",
		"android.instances.saved": "Instancias guardadas",
		"android.instances.subtitle": "Conéctate a tu servidor TwiCC existente mediante un túnel HTTPS.",
		"android.instances.title": "TwiCC",
		"android.language.errors.changed": "El idioma de la aplicación cambió. Selecciona el idioma de nuevo.",
		"android.language.errors.invalidRevision": "La solicitud de idioma de la aplicación no es válida. Recarga esta página e inténtalo de nuevo.",
		"android.language.errors.revisionExhausted": "El idioma de la aplicación no se puede cambiar.",
		"android.language.errors.saveFailed": "No se pudo guardar el idioma de la aplicación. Inténtalo de nuevo.",
		"android.language.errors.staleDocument": "Recarga esta página antes de cambiar el idioma de la aplicación.",
		"android.language.errors.unsupported": "Este idioma no está disponible en la aplicación Android. Actualiza la aplicación y reintenta.",
		"android.language.errors.updateApp": "Actualiza la aplicación Android para sincronizar el idioma de la interfaz.",
		"android.language.errors.updateServer": "Actualiza este servidor TwiCC para sincronizar el idioma de la interfaz.",
		"android.push.channels.attention": "Preguntas y aprobaciones",
		"android.push.channels.finished": "Trabajo finalizado",
		"android.push.channels.peer": "Mensajes y solicitudes de pares",
		"android.push.distributorLabel": "Notificaciones de TwiCC",
		"android.push.errors.updateApp": "Las notificaciones de Android no están disponibles. Actualiza la aplicación Android y reintenta.",
		"android.push.errors.updateServer": "Actualiza este servidor TwiCC para usar notificaciones de Android detalladas. Hasta entonces, las notificaciones muestran un mensaje genérico.",
		"android.push.extraUsageBody": "{sentence}\n{usage}",
		"android.push.finishedWithShells": "{finished} — {shells}",
		"android.push.genericBody": "Abre TwiCC para ver esta notificación.",
		"android.push.genericTitle": "Notificación de TwiCC",
		"android.push.peerBody": "«{title}»\n{preview}",
		"android.push.peerBodyWithProject": "{message}\nProyecto: {project}",
		"android.push.peerBodyWithSession": "{message}\nSesión: {session}",
		"android.push.peerRequestBody": "{peer} quiere emparejarse con tu instancia.\nDirección: {address}",
		"android.push.projectWithParent": "{parent} › {project}",
		"android.push.soundTitle": "TwiCC — {sound}",
		"android.push.titleWithInstance": "{title} · {instance}",
		"android.share.addInstanceFirst": "Añade primero una instancia de TwiCC.",
		"android.share.cancelled": "Se canceló la acción de compartir.",
		"android.share.chooserTitle": "¿Compartir con qué TwiCC?",
		"android.share.errors.unknownShare": "Este contenido compartido ya no está disponible.",
		"android.share.errors.updateApp": "Actualiza la aplicación TwiCC para compartir archivos.",
		"android.share.filesRejected": "No se pudo compartir {count} archivo. | No se pudieron compartir {count} archivos.",
		"android.share.interrupted": "Se interrumpió la acción de compartir. Vuelve a compartir.",
		"android.share.nothingToShare": "No hay nada que compartir.",
		"android.share.shareAgain": "Vuelve a compartir.",
		"android.share.textFailed": "No se pudo compartir el texto.",
		"android.share.updateServer": "Actualiza el servidor TwiCC para compartir archivos.",
		"android.speech.batteryAdvice": "Puedes escuchar la cronología sin cambiar los ajustes de batería. Android puede retrasar o interrumpir la lectura en segundo plano o con la pantalla apagada. Permite el uso de batería sin restricciones para TwiCC para mejorar la escucha en segundo plano. Puedes cambiarlo después en Ajustes de Android → Aplicaciones → TwiCC → Batería.\n\nContinúa sin cambios para empezar ahora, o abre Ajustes y vuelve a activar la escucha.",
		"android.speech.batteryTitle": "Escucha de la cronología y batería",
		"android.speech.channel": "Lectura de la cronología",
		"android.speech.continueWithoutChanges": "Continuar sin cambios",
		"android.speech.errors.androidStopped": "Android detuvo la lectura. Iníciala de nuevo.",
		"android.speech.errors.audioEmpty": "El audio TTS está vacío",
		"android.speech.errors.audioFormat": "Formato de audio de lectura no compatible",
		"android.speech.errors.audioRequest": "La solicitud TTS falló ({status})",
		"android.speech.errors.audioStorage": "No se pudo guardar el audio de lectura en este dispositivo",
		"android.speech.errors.batteryChoiceRequired": "Elige cómo continuar en el diálogo de consejos de batería.",
		"android.speech.errors.changeFailed": "No se pudo cambiar la reproducción de lectura. Recarga la página y reintenta.",
		"android.speech.errors.cookieSupport": "La lectura nativa requiere un WebView compatible con GET_COOKIE_INFO. Actualiza Android System WebView.",
		"android.speech.errors.credentialsUnavailable": "Vuelve a abrir esta instancia e inicia la lectura de nuevo.",
		"android.speech.errors.failed": "La lectura falló",
		"android.speech.errors.generationFailed": "Falló la generación de lectura",
		"android.speech.errors.instanceChanged": "La instancia activa cambió.",
		"android.speech.errors.instanceClosed": "La instancia activa se cerró. Inicia la lectura de nuevo para continuar.",
		"android.speech.errors.instanceRequired": "Abre una instancia guardada antes de iniciar la lectura.",
		"android.speech.errors.interrupted": "La reproducción de audio se interrumpió.",
		"android.speech.errors.playbackChanged": "La reproducción de lectura cambió. Reintenta.",
		"android.speech.errors.playbackFailed": "La reproducción de audio no pudo iniciarse.",
		"android.speech.errors.retryPlayback": "No se pudo acceder a TwiCC. Inicia la reproducción de nuevo.",
		"android.speech.errors.staleDocument": "Recarga esta página y vuelve a intentar la lectura.",
		"android.speech.errors.staleSession": "Esta notificación pertenece a una sesión de lectura anterior.",
		"android.speech.errors.stopping": "La lectura se está deteniendo. Espera un momento y reintenta.",
		"android.speech.errors.updateRequired": "La lectura no está disponible. Actualiza la aplicación Android y reintenta.",
		"android.speech.errors.visibleRequired": "Abre TwiCC antes de iniciar la lectura.",
		"android.speech.notificationTitle": "{name} · Lectura",
		"android.speech.notificationsRequired": "Activa las notificaciones de lectura para usar Omitir y Detener todo en segundo plano. Después, inicia la lectura de nuevo.",
		"android.speech.openSettings": "Abrir Ajustes",
		"android.speech.pauseTimeline": "Pausar",
		"android.speech.preparing": "Preparando",
		"android.speech.reading": "Leyendo",
		"android.speech.reconnecting": "Reconectando",
		"android.speech.recoveryAnnouncement": "Conexión restablecida. Los mensajes recibidos durante la interrupción no se leerán. La lectura automática se reanuda.",
		"android.speech.resumeTimeline": "Reanudar",
		"android.speech.settingsTitle": "Se requieren ajustes de lectura",
		"android.speech.skip": "Omitir",
		"android.speech.stopAll": "Detener",
		"android.speech.stopping": "Deteniendo",
		"android.speech.timelinePaused": "Lectura de la cronología en pausa",
		"android.speech.waiting": "En espera",
		"backend.tts.adaptationStopped": "La adaptación del texto se detuvo antes del final",
		"backend.tts.apiKeyRequired": "TWICC_OPENROUTER_API_KEY no está definida. Añádela a {path} y reinicia TwiCC.",
		"backend.tts.audioCut": "El audio se detuvo antes del final",
		"backend.tts.audioExpired": "El audio expiró antes de la reproducción",
		"backend.tts.audioGone": "El audio ya no está disponible",
		"backend.tts.authenticationExpired": "La autenticación expiró. Abre TwiCC e inicia sesión de nuevo.",
		"backend.tts.catchupIncomplete": "No se pudieron cargar algunos mensajes. Activa de nuevo la lectura de la cronología.",
		"backend.tts.chooseMp3": "La salida del script parece MP3: elige MP3",
		"backend.tts.chooseWav": "La salida del script parece WAV: elige WAV",
		"backend.tts.commandMissing": "Esta configuración de script no tiene comando",
		"backend.tts.configMatches": "'config_id' debe ser igual a 'script_id'",
		"backend.tts.configNotSaved": "Esta configuración aún no está guardada: inténtalo de nuevo",
		"backend.tts.configNotValidated": "Esta configuración de script no está validada: pruébala de nuevo en la configuración",
		"backend.tts.configurationUnavailable": "La síntesis de voz no está disponible. Revisa la configuración activa.",
		"backend.tts.failed": "Falló la síntesis de voz",
		"backend.tts.fieldString": "'{field}' debe ser una cadena",
		"backend.tts.flacUnsupported": "La salida del script parece audio FLAC, que TwiCC no reproduce",
		"backend.tts.formatChoices": "'response_format' debe ser uno de: {choices}",
		"backend.tts.invalidCommand": "No se pudo iniciar la voz. Recarga la página e inténtalo de nuevo.",
		"backend.tts.modelRequired": "'model' debe ser una cadena no vacía",
		"backend.tts.mp4Unsupported": "La salida del script parece audio MP4, que TwiCC no reproduce",
		"backend.tts.noAudio": "El script no generó audio",
		"backend.tts.notMp3": "La salida del script no es MP3",
		"backend.tts.notWav": "La salida del script no es WAV",
		"backend.tts.nothingToRead": "No hay nada que leer en voz alta en este texto",
		"backend.tts.oggUnsupported": "La salida del script parece audio Ogg, que TwiCC no reproduce",
		"backend.tts.openrouterStatus": "OpenRouter devolvió HTTP {status}",
		"backend.tts.openrouterTimeout": "OpenRouter no respondió a tiempo",
		"backend.tts.openrouterUnreachable": "No se pudo conectar con OpenRouter",
		"backend.tts.originChoices": "'origin' debe ser uno de: {choices}",
		"backend.tts.partFormatChanged": "El formato del audio cambió entre dos partes del texto",
		"backend.tts.pcmRateRequired": "Esta configuración de script necesita una frecuencia de muestreo para PCM",
		"backend.tts.provider400Hint": "El proveedor devolvió 400. Revisa el modelo, la voz, el formato y la longitud del texto.",
		"backend.tts.scopeUnavailable": "La lectura de la cronología se detuvo. Elige otra cronología.",
		"backend.tts.scriptAudioLarge": "El audio del script es demasiado grande",
		"backend.tts.scriptExit": "El script falló (estado de salida {status})",
		"backend.tts.scriptId": "'script_id' debe ser una cadena no vacía",
		"backend.tts.scriptMissing": "Esta configuración de script no existe",
		"backend.tts.scriptOutputPath": "La salida del script no es una única ruta absoluta",
		"backend.tts.scriptPathReused": "El script devolvió la misma ruta dos veces",
		"backend.tts.scriptSignal": "El script se detuvo por la señal {signal}",
		"backend.tts.scriptStalled": "El script dejó de enviar audio",
		"backend.tts.scriptStart": "No se pudo iniciar el script",
		"backend.tts.scriptUnreadable": "No se puede leer el archivo del script",
		"backend.tts.sessionLost": "La voz se detuvo. Inicia la reproducción o activa de nuevo la lectura de la cronología.",
		"backend.tts.speedNumber": "'speed' debe ser un número positivo finito",
		"backend.tts.stopped": "La síntesis de voz se detuvo",
		"backend.tts.summaryChanged": "El resumen guardado cambió. Actualízalo antes de leerlo.",
		"backend.tts.summaryFingerprint": "'summary_result_hash' debe ser la huella del resultado guardado",
		"backend.tts.summaryGone": "El resumen ya no está disponible",
		"backend.tts.summaryHandle": "'summary_id' debe ser un identificador no vacío",
		"backend.tts.summaryHashRequiresSaved": "'summary_result_hash' requiere 'saved_summary_id'",
		"backend.tts.summaryReference": "Un resumen necesita exactamente una referencia, sin texto ni prueba de configuración",
		"backend.tts.summarySavedGone": "El resumen guardado ya no está disponible",
		"backend.tts.summarySavedId": "'saved_summary_id' debe ser un entero positivo",
		"backend.tts.summaryStopped": "El resumen se detuvo antes del final",
		"backend.tts.textRequired": "'text' debe ser una cadena no vacía",
		"backend.tts.textTooLong": "El texto es demasiado largo para enviarlo",
		"backend.tts.wav16bit": "El WAV del script no es PCM de 16 bits",
		"backend.tts.wavFormat": "El WAV del script tiene una frecuencia de muestreo o un número de canales no compatible",
		"common.actions.cancel": "Cancelar",
		"common.actions.ok": "Aceptar",
		"common.actions.retry": "Reintentar",
		"common.actions.save": "Guardar",
		"common.android.errors.actionFailed": "No se pudo completar esta acción. Recarga esta página e inténtalo de nuevo.",
		"common.android.errors.closed": "Se cerró la conexión con la aplicación de Android. Recarga esta página e inténtalo de nuevo.",
		"common.android.errors.invalidNotification": "Destino de notificación no válido.",
		"common.android.errors.speechPreparing": "La voz se está preparando. Inténtalo de nuevo en un momento.",
		"common.android.errors.tooLarge": "Esta acción contiene demasiados datos. Prueba con una selección más pequeña.",
		"common.android.errors.unreachable": "No se pudo contactar con la aplicación de Android. Recarga esta página e inténtalo de nuevo.",
		"common.labels.unknown": "Desconocido",
		"common.sessionCount": "{count} sesión | {count} sesiones",
		"composer.status.startingProvider": "Iniciando el proceso de {provider}…",
		"navigation.android.active": "Activa",
		"navigation.android.browser": "Abrir en el navegador",
		"navigation.android.copyUrl": "Copiar URL actual",
		"navigation.android.forceRefresh": "Recargar página (sin caché)",
		"navigation.android.manage": "Administrar instancias",
		"navigation.android.menu": "Menú de la aplicación Android",
		"navigation.android.refresh": "Actualizar",
		"navigation.android.refreshHint": "Recarga esta página y omite su caché de recursos. Tu inicio de sesión y tus preferencias se conservan. Puedes perder el texto sin guardar.",
		"navigation.android.refreshQuestion": "¿Forzar actualización?",
		"navigation.android.reload": "Recargar página",
		"navigation.android.serverHome": "Inicio del servidor",
		"navigation.android.unsupportedState": "Estado de la aplicación Android no compatible.",
		"navigation.android.urlCopied": "URL copiada",
		"peer.toast.unnamedInstance": "Una instancia",
		"project.projectless.sessions": "Sesiones sin proyecto",
		"session.notifications.activityTimeout": "{provider} se detuvo: sin actividad durante 3 horas",
		"session.notifications.agentStoppedBeforeAck": "El agente se detuvo antes de confirmar la recepción de tu mensaje.",
		"session.notifications.approval": "🖐️ {provider} necesita tu aprobación",
		"session.notifications.attention": "{provider} necesita tu atención",
		"session.notifications.body": "Proyecto: {project}\nSesión: {session}",
		"session.notifications.creditsRemaining": "Queda {count} crédito. | Quedan {count} créditos.",
		"session.notifications.creditsUsed": "Se usó {used} crédito. | Se usaron {used} créditos.",
		"session.notifications.creditsUsedOf": "Se usó {used} de {limit} crédito. | Se usaron {used} de {limit} créditos.",
		"session.notifications.enabledLabel": "Notificaciones activadas",
		"session.notifications.errors.update": "No se pudieron actualizar las notificaciones de la sesión",
		"session.notifications.extraUsageSentence": "{provider} está usando actualmente tu crédito de uso adicional, que se factura aparte de tu plan.",
		"session.notifications.extraUsageTitle": "{provider} — Comenzó el uso adicional",
		"session.notifications.finished": "{provider} terminó de trabajar",
		"session.notifications.instance": "una instancia",
		"session.notifications.invalidTitle": "Título no válido",
		"session.notifications.invalidTitleDetail": "Título de sesión no válido: {error}",
		"session.notifications.invalidTitleUnknown": "Título de sesión no válido: error desconocido",
		"session.notifications.moneyUsed": "{used} {currency} usados.",
		"session.notifications.moneyUsedOf": "{used} de {limit} {currency} usados.",
		"session.notifications.mute": "Silenciar",
		"session.notifications.muteTooltip": "Notificaciones activadas — haz clic para silenciar la notificación de “terminó de trabajar” y dejar de marcar esta sesión como no leída",
		"session.notifications.mutedLabel": "Silenciada",
		"session.notifications.notConnected": "Sin conexión",
		"session.notifications.peerAccepted": "\"{peer}\" aceptó tu solicitud de par",
		"session.notifications.peerDelivered": "Tu mensaje{title} a \"{peer}\" fue entregado",
		"session.notifications.peerDone": "\"{peer}\" marcó tu mensaje{title} como terminado",
		"session.notifications.peerMessage": "Mensaje de {peer}",
		"session.notifications.peerRefused": "Tu mensaje{title} a \"{peer}\" fue rechazado",
		"session.notifications.peerReply": "Respuesta de {peer}",
		"session.notifications.peerRequest": "Solicitud de par",
		"session.notifications.peerRequestFrom": "Solicitud de par de {peer}",
		"session.notifications.peerVerification": "\"{peer}\" aceptó tu solicitud — completa la verificación del código para activar la conexión",
		"session.notifications.providerDisabled": "No se puede enviar a {provider}: está desactivado. Actívalo en Configuración → Proveedores.",
		"session.notifications.question": "🖐️ {provider} tiene una pregunta para ti",
		"session.notifications.settingsInvalid": "Un valor de la configuración no es válido.",
		"session.notifications.shells": "{count} shell en segundo plano sigue en ejecución | {count} shells en segundo plano siguen en ejecución",
		"session.notifications.startTimeout": "{provider} se detuvo: no pudo iniciarse en 1 minuto",
		"session.notifications.terminated": "{provider} terminó por un error",
		"session.notifications.turnFinished": "{provider} terminó su turno",
		"session.notifications.unknownError": "Error desconocido",
		"session.notifications.unmuteTooltip": "Silenciada — haz clic para restaurar la notificación de “terminó de trabajar” y el indicador de no leído",
		"session.notifications.updateAvailable": "TwiCC v{version} está disponible",
		"session.notifications.viewChanges": "Ver cambios",
		"session.speech.errors.cut": "El audio se detuvo antes del final",
		"session.speech.errors.gone": "El audio ya no está disponible",
		"session.speech.errors.identityRequired": "Se requiere una identidad de resumen",
		"session.speech.errors.initializing": "La voz nativa se está iniciando. Inténtalo de nuevo.",
		"session.speech.errors.nativeUnavailable": "La voz nativa no está disponible. Vuelve a abrir esta página.",
		"session.speech.errors.noConfig": "No hay ninguna configuración activa de texto a voz",
		"session.speech.errors.refused": "El navegador rechazó reproducir el audio",
		"session.speech.errors.requestFailed": "Falló la solicitud ({status})",
		"session.speech.errors.startFailed": "No se pudo iniciar la voz. Recarga la página e inténtalo de nuevo.",
		"session.speech.errors.summaryGone": "El resumen ya no está disponible",
		"session.speech.errors.unavailable": "La voz no está disponible. Recarga la página e inténtalo de nuevo.",
		"session.speech.errors.unreachable": "No se pudo conectar con TwiCC",
		"settings.general.language.label": "Idioma",
		"settings.notifications.sounds.beep": "Beep",
		"settings.notifications.sounds.bloop": "Bloop",
		"settings.notifications.sounds.chime": "Chime",
		"settings.notifications.sounds.knock": "Knock",
		"settings.notifications.sounds.ping": "Ping",
		"settings.notifications.sounds.pop": "Pop",
		"settings.notifications.sounds.ripple": "Ripple",
		"settings.notifications.sounds.signal": "Signal",
		"settings.notifications.sounds.sweep": "Sweep",
		"settings.notifications.sounds.tink": "Tink",
		"settings.notifications.targets.extraUsage": "Uso adicional",
		"workspace.projectCount": "{count} proyecto | {count} proyectos"
	};
})), Gh = /* @__PURE__ */ c({ default: () => Uh }), Kh = o((() => {
	Wh();
})), qh = /* @__PURE__ */ s(((e, t) => {
	(function(n, r) {
		typeof e == "object" && t !== void 0 ? t.exports = r(Ch()) : typeof define == "function" && define.amd ? define(["dayjs"], r) : (n = typeof globalThis < "u" ? globalThis : n || self).dayjs_locale_es = r(n.dayjs);
	})(e, (function(e) {
		function t(e) {
			return e && typeof e == "object" && "default" in e ? e : { default: e };
		}
		var n = t(e), r = {
			name: "es",
			monthsShort: "ene_feb_mar_abr_may_jun_jul_ago_sep_oct_nov_dic".split("_"),
			weekdays: "domingo_lunes_martes_miércoles_jueves_viernes_sábado".split("_"),
			weekdaysShort: "dom._lun._mar._mié._jue._vie._sáb.".split("_"),
			weekdaysMin: "do_lu_ma_mi_ju_vi_sá".split("_"),
			months: "enero_febrero_marzo_abril_mayo_junio_julio_agosto_septiembre_octubre_noviembre_diciembre".split("_"),
			weekStart: 1,
			formats: {
				LT: "H:mm",
				LTS: "H:mm:ss",
				L: "DD/MM/YYYY",
				LL: "D [de] MMMM [de] YYYY",
				LLL: "D [de] MMMM [de] YYYY H:mm",
				LLLL: "dddd, D [de] MMMM [de] YYYY H:mm"
			},
			relativeTime: {
				future: "en %s",
				past: "hace %s",
				s: "unos segundos",
				m: "un minuto",
				mm: "%d minutos",
				h: "una hora",
				hh: "%d horas",
				d: "un día",
				dd: "%d días",
				M: "un mes",
				MM: "%d meses",
				y: "un año",
				yy: "%d años"
			},
			ordinal: function(e) {
				return e + "º";
			}
		};
		return n.default.locale(r, null, !0), r;
	}));
})), Jh = /* @__PURE__ */ c({ default: () => Xh }), Yh, Xh, Zh = o((() => {
	Lh(), Ih(), Yh = {
		$code: "es",
		$name: "Español",
		$dir: "ltr",
		carousel: "Carrusel",
		clearEntry: "Borrar entrada",
		close: "Cerrar",
		copied: "Copiado",
		copy: "Copiar",
		currentValue: "Valor actual",
		decrement: "Disminuir",
		dropFileHere: "Drop file here or click to browse",
		dropFilesHere: "Drop files here or click to browse",
		error: "Error",
		goToSlide: (e, t) => `Ir a la diapositiva ${e} de ${t}`,
		hidePassword: "Ocultar contraseña",
		increment: "Aumentar",
		loading: "Cargando",
		nextSlide: "Siguiente diapositiva",
		numOptionsSelected: (e) => e === 0 ? "No hay opciones seleccionadas" : e === 1 ? "1 opción seleccionada" : `${e} opci\xF3n seleccionada`,
		pauseAnimation: "Pausar animación",
		playAnimation: "Reproducir animación",
		previousSlide: "Diapositiva anterior",
		progress: "Progreso",
		remove: "Eliminar",
		resize: "Cambiar el tamaño",
		scrollableRegion: "Región desplazable",
		scrollToEnd: "Desplazarse hasta el final",
		scrollToStart: "Desplazarse al inicio",
		selectAColorFromTheScreen: "Seleccione un color de la pantalla",
		showPassword: "Mostrar contraseña",
		slideNum: (e) => `Diapositiva ${e}`,
		toggleColorFormat: "Alternar formato de color",
		zoomIn: "Acercar",
		zoomOut: "Alejar"
	}, Th(Yh), Xh = Yh;
})), Qh, $h = o((() => {
	Qh = {
		"android.browser.errors.applicationUnavailable": "Aucune application ne peut ouvrir ce lien.",
		"android.browser.errors.browserUnavailable": "Aucun navigateur n’est disponible pour ouvrir ce lien.",
		"android.browser.errors.certificate": "Le certificat HTTPS ne peut pas être vérifié. Vérifiez le certificat du tunnel et la date de votre téléphone.",
		"android.browser.errors.engineStart": "{engine} ne peut pas démarrer. Vérifiez l’installation du moteur, puis rouvrez TwiCC.",
		"android.browser.errors.httpStatus": "Le serveur a renvoyé HTTP {status}. Vérifiez votre tunnel ou votre serveur, puis réessayez.",
		"android.browser.errors.instanceRemoved": "Cette instance n’est plus enregistrée.",
		"android.browser.errors.linkUnsupported": "Ce type de lien n’est pas pris en charge.",
		"android.browser.errors.pageBlocked": "Cette page ne peut pas s’ouvrir dans TwiCC. Réessayez pour revenir à votre serveur.",
		"android.browser.errors.rendererStopped": "La page s’est arrêtée de façon inattendue. Réessayez pour rouvrir TwiCC.",
		"android.browser.errors.sessionClosed": "La session du navigateur est fermée.",
		"android.browser.errors.unreachable": "Impossible de joindre {name}. Vérifiez votre connexion et le tunnel HTTPS, puis réessayez.",
		"android.browser.errors.webviewProfiles": "Mettez à jour Android System WebView ou Chrome pour utiliser des instances séparées.",
		"android.browser.menuDescription": "Menu de l’application Android pour {name}",
		"android.browser.version": "TwiCC {version} · {engine}",
		"android.downloads.browserRequired": "Ce téléchargement nécessite un navigateur. Ouvrez la page dans votre navigateur pour enregistrer les exports blob ou data.",
		"android.downloads.errors.failed": "Échec du téléchargement. Vérifiez votre connexion et réessayez.",
		"android.downloads.errors.saveUnavailable": "Ce téléchargement ne peut pas être enregistré. Ouvrez la page dans votre navigateur.",
		"android.downloads.errors.startFailed": "Le téléchargement ne peut pas démarrer. Ouvrez cette page dans votre navigateur.",
		"android.downloads.saved": "{filename} enregistré dans Téléchargements.",
		"android.downloads.saving": "Enregistrement de {filename} dans Téléchargements…",
		"android.downloads.started": "Téléchargement démarré. Consultez la notification de téléchargement Android.",
		"android.files.errors.folderUnsupported": "Le téléversement de dossiers n’est pas disponible. Sélectionnez des fichiers individuels.",
		"android.files.errors.pickerUnavailable": "Aucun sélecteur de fichiers n’est disponible.",
		"android.files.errors.readFailed": "Les fichiers sélectionnés ne peuvent pas être lus. Réessayez.",
		"android.instances.add": "Ajouter une instance",
		"android.instances.addressHint": "HTTPS uniquement. Une nouvelle adresse nécessite une nouvelle connexion.",
		"android.instances.addressLabel": "Adresse du serveur",
		"android.instances.editDescription": "Modifier {name}",
		"android.instances.editTitle": "Modifier l’instance",
		"android.instances.emptyBody": "Ajoutez l’adresse de votre serveur TwiCC pour commencer.",
		"android.instances.emptyTitle": "Aucune instance pour le moment",
		"android.instances.errors.duplicate": "Cette adresse de serveur est déjà enregistrée.",
		"android.instances.errors.httpsRequired": "Utilisez une adresse HTTPS, comme https://twicc.example.com.",
		"android.instances.errors.invalidAddress": "Saisissez une adresse HTTPS valide.",
		"android.instances.errors.invalidPort": "Saisissez un numéro de port valide.",
		"android.instances.errors.originRequired": "Utilisez l’adresse du serveur sans identifiants, requête ni fragment.",
		"android.instances.errors.rootRequired": "Utilisez l’adresse racine du serveur, sans chemin de page.",
		"android.instances.lastUsed": "Dernière utilisation",
		"android.instances.nameLabel": "Nom (facultatif)",
		"android.instances.openDescription": "Ouvrir {name}, {address}",
		"android.instances.remove": "Retirer",
		"android.instances.removeDescription": "Retirer {name}",
		"android.instances.removeMessage": "Retirez cette adresse et demandez la suppression de sa connexion et de son stockage Web dans chaque moteur. Le serveur reste inchangé.",
		"android.instances.removeTitle": "Retirer {name} ?",
		"android.instances.saved": "Instances enregistrées",
		"android.instances.subtitle": "Connectez-vous à votre serveur TwiCC existant via un tunnel HTTPS.",
		"android.instances.title": "TwiCC",
		"android.language.errors.changed": "La langue de l’application a changé. Sélectionnez à nouveau la langue.",
		"android.language.errors.invalidRevision": "La demande de langue de l’application est invalide. Rechargez cette page et réessayez.",
		"android.language.errors.revisionExhausted": "La langue de l’application ne peut pas changer.",
		"android.language.errors.saveFailed": "Impossible d’enregistrer la langue de l’application. Réessayez.",
		"android.language.errors.staleDocument": "Rechargez cette page avant de changer la langue de l’application.",
		"android.language.errors.unsupported": "Cette langue n’est pas disponible dans l’application Android. Mettez à jour l’application et réessayez.",
		"android.language.errors.updateApp": "Mettez à jour l’application Android pour synchroniser la langue de l’interface.",
		"android.language.errors.updateServer": "Mettez à jour ce serveur TwiCC pour synchroniser la langue de l’interface.",
		"android.push.channels.attention": "Questions et approbations",
		"android.push.channels.finished": "Travail terminé",
		"android.push.channels.peer": "Messages et demandes des pairs",
		"android.push.distributorLabel": "Notifications TwiCC",
		"android.push.errors.updateApp": "Les notifications Android ne sont pas disponibles. Mettez à jour l’application Android et réessayez.",
		"android.push.errors.updateServer": "Mettez à jour ce serveur TwiCC pour utiliser des notifications Android détaillées. En attendant, les notifications affichent un message générique.",
		"android.push.extraUsageBody": "{sentence}\n{usage}",
		"android.push.finishedWithShells": "{finished} — {shells}",
		"android.push.genericBody": "Ouvrez TwiCC pour consulter cette notification.",
		"android.push.genericTitle": "Notification TwiCC",
		"android.push.peerBody": "« {title} »\n{preview}",
		"android.push.peerBodyWithProject": "{message}\nProjet : {project}",
		"android.push.peerBodyWithSession": "{message}\nSession : {session}",
		"android.push.peerRequestBody": "{peer} souhaite s’appairer avec votre instance.\nAdresse : {address}",
		"android.push.projectWithParent": "{parent} › {project}",
		"android.push.soundTitle": "TwiCC — {sound}",
		"android.push.titleWithInstance": "{title} · {instance}",
		"android.share.addInstanceFirst": "Ajoutez d’abord une instance TwiCC.",
		"android.share.cancelled": "Partage annulé.",
		"android.share.chooserTitle": "Partager vers quel TwiCC\xA0?",
		"android.share.errors.unknownShare": "Ce partage n’est plus disponible.",
		"android.share.errors.updateApp": "Mettez à jour l’application TwiCC pour partager des fichiers.",
		"android.share.filesRejected": "{count} fichier n’a pas pu être partagé. | {count} fichiers n’ont pas pu être partagés.",
		"android.share.interrupted": "Le partage a été interrompu. Partagez à nouveau.",
		"android.share.nothingToShare": "Rien à partager.",
		"android.share.shareAgain": "Partagez à nouveau.",
		"android.share.textFailed": "Le texte n’a pas pu être partagé.",
		"android.share.updateServer": "Mettez à jour le serveur TwiCC pour partager des fichiers.",
		"android.speech.batteryAdvice": "Vous pouvez écouter la chronologie sans modifier les paramètres de batterie. Android peut retarder ou interrompre la lecture en arrière-plan ou lorsque l’écran est éteint. Autorisez l’utilisation sans restriction de la batterie pour TwiCC afin d’améliorer l’écoute en arrière-plan. Vous pouvez modifier ce réglage dans Paramètres Android → Applications → TwiCC → Batterie.\n\nContinuez sans modification pour commencer, ou ouvrez les paramètres puis réactivez l’écoute.",
		"android.speech.batteryTitle": "Écoute de la chronologie et batterie",
		"android.speech.channel": "Lecture de la chronologie",
		"android.speech.continueWithoutChanges": "Continuer sans modification",
		"android.speech.errors.androidStopped": "Android a arrêté la lecture. Relancez-la.",
		"android.speech.errors.audioEmpty": "L’audio TTS est vide",
		"android.speech.errors.audioFormat": "Format audio de lecture non pris en charge",
		"android.speech.errors.audioRequest": "Échec de la requête TTS ({status})",
		"android.speech.errors.audioStorage": "Impossible d’enregistrer l’audio de lecture sur cet appareil",
		"android.speech.errors.batteryChoiceRequired": "Choisissez comment continuer dans le dialogue de conseil sur la batterie.",
		"android.speech.errors.changeFailed": "Impossible de modifier la lecture. Rechargez la page et réessayez.",
		"android.speech.errors.cookieSupport": "La lecture native nécessite un WebView avec la prise en charge de GET_COOKIE_INFO. Mettez à jour Android System WebView.",
		"android.speech.errors.credentialsUnavailable": "Rouvrez cette instance, puis relancez la lecture.",
		"android.speech.errors.failed": "Échec de la lecture",
		"android.speech.errors.generationFailed": "Échec de la génération de la lecture",
		"android.speech.errors.instanceChanged": "L’instance active a changé.",
		"android.speech.errors.instanceClosed": "L’instance active a été fermée. Relancez la lecture pour continuer.",
		"android.speech.errors.instanceRequired": "Ouvrez une instance enregistrée avant de lancer la lecture.",
		"android.speech.errors.interrupted": "La lecture audio a été interrompue.",
		"android.speech.errors.playbackChanged": "La lecture a changé. Réessayez.",
		"android.speech.errors.playbackFailed": "La lecture audio ne peut pas démarrer.",
		"android.speech.errors.retryPlayback": "Impossible de joindre TwiCC. Relancez la lecture.",
		"android.speech.errors.staleDocument": "Rechargez cette page, puis réessayez la lecture.",
		"android.speech.errors.staleSession": "Cette notification appartient à une ancienne session de lecture.",
		"android.speech.errors.stopping": "La lecture s’arrête. Attendez un instant, puis réessayez.",
		"android.speech.errors.updateRequired": "La lecture n’est pas disponible. Mettez à jour l’application Android et réessayez.",
		"android.speech.errors.visibleRequired": "Ouvrez TwiCC avant de lancer la lecture.",
		"android.speech.notificationTitle": "{name} · Lecture",
		"android.speech.notificationsRequired": "Activez les notifications de lecture pour utiliser Passer et Tout arrêter en arrière-plan. Relancez ensuite la lecture.",
		"android.speech.openSettings": "Ouvrir les paramètres",
		"android.speech.pauseTimeline": "Pause",
		"android.speech.preparing": "Préparation",
		"android.speech.reading": "Lecture",
		"android.speech.reconnecting": "Reconnexion",
		"android.speech.recoveryAnnouncement": "Connexion rétablie. Les messages reçus pendant la coupure ne seront pas lus. La lecture automatique reprend.",
		"android.speech.resumeTimeline": "Reprendre",
		"android.speech.settingsTitle": "Paramètres de lecture requis",
		"android.speech.skip": "Passer",
		"android.speech.stopAll": "Arrêter",
		"android.speech.stopping": "Arrêt",
		"android.speech.timelinePaused": "Lecture de la chronologie en pause",
		"android.speech.waiting": "En attente",
		"backend.tts.adaptationStopped": "L'adaptation du texte s'est arrêtée avant la fin",
		"backend.tts.apiKeyRequired": "TWICC_OPENROUTER_API_KEY n'est pas définie. Ajoutez-la à {path} et redémarrez TwiCC.",
		"backend.tts.audioCut": "L'audio s'est arrêté avant la fin",
		"backend.tts.audioExpired": "L'audio a expiré avant la lecture",
		"backend.tts.audioGone": "L'audio n'est plus disponible",
		"backend.tts.authenticationExpired": "L'authentification a expiré. Ouvrez TwiCC et reconnectez-vous.",
		"backend.tts.catchupIncomplete": "Certains messages n'ont pas pu être chargés. Réactivez la lecture de la chronologie.",
		"backend.tts.chooseMp3": "La sortie du script ressemble à du MP3\xA0: choisissez MP3",
		"backend.tts.chooseWav": "La sortie du script ressemble à du WAV\xA0: choisissez WAV",
		"backend.tts.commandMissing": "Cette configuration de script n'a pas de commande",
		"backend.tts.configMatches": "'config_id' doit être égal à 'script_id'",
		"backend.tts.configNotSaved": "Cette configuration n'est pas encore enregistrée\xA0: réessayez",
		"backend.tts.configNotValidated": "Cette configuration de script n'est pas validée\xA0: testez-la de nouveau dans les paramètres",
		"backend.tts.configurationUnavailable": "La synthèse vocale est indisponible. Vérifiez la configuration active.",
		"backend.tts.failed": "Échec de la synthèse vocale",
		"backend.tts.fieldString": "'{field}' doit être une chaîne de caractères",
		"backend.tts.flacUnsupported": "La sortie du script ressemble à de l'audio FLAC, que TwiCC ne lit pas",
		"backend.tts.formatChoices": "'response_format' doit être l'une des valeurs suivantes\xA0: {choices}",
		"backend.tts.invalidCommand": "La lecture vocale n'a pas pu démarrer. Rechargez la page et réessayez.",
		"backend.tts.modelRequired": "'model' doit être une chaîne non vide",
		"backend.tts.mp4Unsupported": "La sortie du script ressemble à de l'audio MP4, que TwiCC ne lit pas",
		"backend.tts.noAudio": "Le script n'a produit aucun audio",
		"backend.tts.notMp3": "La sortie du script n'est pas du MP3",
		"backend.tts.notWav": "La sortie du script n'est pas du WAV",
		"backend.tts.nothingToRead": "Il n'y a rien à lire à voix haute dans ce texte",
		"backend.tts.oggUnsupported": "La sortie du script ressemble à de l'audio Ogg, que TwiCC ne lit pas",
		"backend.tts.openrouterStatus": "OpenRouter a renvoyé HTTP {status}",
		"backend.tts.openrouterTimeout": "OpenRouter n'a pas répondu à temps",
		"backend.tts.openrouterUnreachable": "Impossible de joindre OpenRouter",
		"backend.tts.originChoices": "'origin' doit être l'une des valeurs suivantes\xA0: {choices}",
		"backend.tts.partFormatChanged": "Le format audio a changé entre deux parties du texte",
		"backend.tts.pcmRateRequired": "Cette configuration de script nécessite une fréquence d'échantillonnage pour le PCM",
		"backend.tts.provider400Hint": "Le fournisseur a renvoyé 400. Vérifiez le modèle, la voix, le format et la longueur du texte.",
		"backend.tts.scopeUnavailable": "La lecture de la chronologie s'est arrêtée. Choisissez une autre chronologie.",
		"backend.tts.scriptAudioLarge": "L'audio du script est trop volumineux",
		"backend.tts.scriptExit": "Le script a échoué (code de sortie {status})",
		"backend.tts.scriptId": "'script_id' doit être une chaîne non vide",
		"backend.tts.scriptMissing": "Cette configuration de script n'existe pas",
		"backend.tts.scriptOutputPath": "La sortie du script n'est pas un unique chemin absolu",
		"backend.tts.scriptPathReused": "Le script a renvoyé deux fois le même chemin",
		"backend.tts.scriptSignal": "Le script a été arrêté par le signal {signal}",
		"backend.tts.scriptStalled": "Le script a cessé d'envoyer de l'audio",
		"backend.tts.scriptStart": "Le script n'a pas pu démarrer",
		"backend.tts.scriptUnreadable": "Le fichier du script est illisible",
		"backend.tts.sessionLost": "La lecture vocale s'est arrêtée. Relancez la lecture ou réactivez la lecture de la chronologie.",
		"backend.tts.speedNumber": "'speed' doit être un nombre fini strictement positif",
		"backend.tts.stopped": "Synthèse vocale arrêtée",
		"backend.tts.summaryChanged": "Le résumé enregistré a changé. Actualisez-le avant la lecture.",
		"backend.tts.summaryFingerprint": "'summary_result_hash' doit être l'empreinte du résultat enregistré",
		"backend.tts.summaryGone": "Le résumé n'est plus disponible",
		"backend.tts.summaryHandle": "'summary_id' doit être un handle non vide",
		"backend.tts.summaryHashRequiresSaved": "'summary_result_hash' nécessite 'saved_summary_id'",
		"backend.tts.summaryReference": "Un résumé nécessite exactement une référence, sans texte ni test de configuration",
		"backend.tts.summarySavedGone": "Le résumé enregistré n'est plus disponible",
		"backend.tts.summarySavedId": "'saved_summary_id' doit être un entier positif",
		"backend.tts.summaryStopped": "Le résumé s'est arrêté avant la fin",
		"backend.tts.textRequired": "'text' doit être une chaîne non vide",
		"backend.tts.textTooLong": "Le texte est trop long pour être envoyé",
		"backend.tts.wav16bit": "Le WAV du script n'est pas du PCM 16 bits",
		"backend.tts.wavFormat": "Le WAV du script a une fréquence d'échantillonnage ou un nombre de canaux non pris en charge",
		"common.actions.cancel": "Annuler",
		"common.actions.ok": "OK",
		"common.actions.retry": "Réessayer",
		"common.actions.save": "Enregistrer",
		"common.android.errors.actionFailed": "Impossible de terminer cette action. Rechargez cette page et réessayez.",
		"common.android.errors.closed": "La connexion à l'application Android s'est fermée. Rechargez cette page et réessayez.",
		"common.android.errors.invalidNotification": "Cible de notification invalide.",
		"common.android.errors.speechPreparing": "La synthèse vocale se prépare. Réessayez dans un instant.",
		"common.android.errors.tooLarge": "Cette action contient trop de données. Essayez avec une sélection plus petite.",
		"common.android.errors.unreachable": "Impossible de contacter l'application Android. Rechargez cette page et réessayez.",
		"common.labels.unknown": "Inconnu",
		"common.sessionCount": "{count} session | {count} sessions",
		"composer.status.startingProvider": "Démarrage du processus {provider}...",
		"navigation.android.active": "Active",
		"navigation.android.browser": "Ouvrir dans le navigateur",
		"navigation.android.copyUrl": "Copier l'URL actuelle",
		"navigation.android.forceRefresh": "Recharger la page (sans cache)",
		"navigation.android.manage": "Gérer les instances",
		"navigation.android.menu": "Menu de l'application Android",
		"navigation.android.refresh": "Actualiser",
		"navigation.android.refreshHint": "Recharge cette page en ignorant son cache de ressources. Votre connexion et vos préférences restent enregistrées. Le texte non enregistré peut être perdu.",
		"navigation.android.refreshQuestion": "Forcer l'actualisation\xA0?",
		"navigation.android.reload": "Recharger la page",
		"navigation.android.serverHome": "Accueil du serveur",
		"navigation.android.unsupportedState": "État de l'application Android non pris en charge.",
		"navigation.android.urlCopied": "URL copiée",
		"peer.toast.unnamedInstance": "Une instance",
		"project.projectless.sessions": "Sessions hors projet",
		"session.notifications.activityTimeout": "{provider} arrêté\xA0: aucune activité depuis 3 heures",
		"session.notifications.agentStoppedBeforeAck": "L'agent s'est arrêté avant d'avoir confirmé la réception de votre message.",
		"session.notifications.approval": "🖐️ {provider} a besoin de votre approbation",
		"session.notifications.attention": "{provider} a besoin de votre attention",
		"session.notifications.body": "Projet\xA0: {project}\nSession\xA0: {session}",
		"session.notifications.creditsRemaining": "{count} crédit restant. | {count} crédits restants.",
		"session.notifications.creditsUsed": "{used} crédit utilisé. | {used} crédits utilisés.",
		"session.notifications.creditsUsedOf": "{used} crédit utilisé sur {limit}. | {used} crédits utilisés sur {limit}.",
		"session.notifications.enabledLabel": "Notifications activées",
		"session.notifications.errors.update": "Impossible de mettre à jour les notifications de la session",
		"session.notifications.extraUsageSentence": "{provider} utilise actuellement vos crédits d'utilisation supplémentaire, facturés en plus de votre forfait.",
		"session.notifications.extraUsageTitle": "{provider} — Utilisation supplémentaire démarrée",
		"session.notifications.finished": "{provider} a terminé son travail",
		"session.notifications.instance": "une instance",
		"session.notifications.invalidTitle": "Titre invalide",
		"session.notifications.invalidTitleDetail": "Titre de session invalide\xA0: {error}",
		"session.notifications.invalidTitleUnknown": "Titre de session invalide\xA0: erreur inconnue",
		"session.notifications.moneyUsed": "{used} {currency} utilisés.",
		"session.notifications.moneyUsedOf": "{used} {currency} utilisés sur {limit}.",
		"session.notifications.mute": "Mettre en sourdine",
		"session.notifications.muteTooltip": "Notifications activées — cliquez pour désactiver la notification «\xA0terminé\xA0» et ne plus afficher cette session comme non lue",
		"session.notifications.mutedLabel": "En sourdine",
		"session.notifications.notConnected": "Non connecté",
		"session.notifications.peerAccepted": "«\xA0{peer}\xA0» a accepté votre demande de pair",
		"session.notifications.peerDelivered": "Votre message{title} à «\xA0{peer}\xA0» a été transmis",
		"session.notifications.peerDone": "«\xA0{peer}\xA0» a marqué votre message{title} comme traité",
		"session.notifications.peerMessage": "Message de {peer}",
		"session.notifications.peerRefused": "Votre message{title} à «\xA0{peer}\xA0» a été refusé",
		"session.notifications.peerReply": "Réponse de {peer}",
		"session.notifications.peerRequest": "Demande de pair",
		"session.notifications.peerRequestFrom": "Demande de pair de {peer}",
		"session.notifications.peerVerification": "«\xA0{peer}\xA0» a accepté votre demande — terminez la vérification du code pour l'activer",
		"session.notifications.providerDisabled": "Impossible d'envoyer à {provider}\xA0: il est désactivé. Activez-le dans Paramètres → Fournisseurs.",
		"session.notifications.question": "🖐️ {provider} a une question pour vous",
		"session.notifications.settingsInvalid": "Une valeur de paramètre est invalide.",
		"session.notifications.shells": "{count} shell en arrière-plan toujours en cours | {count} shells en arrière-plan toujours en cours",
		"session.notifications.startTimeout": "{provider} arrêté\xA0: démarrage impossible en 1 minute",
		"session.notifications.terminated": "{provider} s'est arrêté à cause d'une erreur",
		"session.notifications.turnFinished": "{provider} a terminé son tour",
		"session.notifications.unknownError": "Erreur inconnue",
		"session.notifications.unmuteTooltip": "En sourdine — cliquez pour rétablir la notification «\xA0terminé\xA0» et l'indicateur de non-lu",
		"session.notifications.updateAvailable": "TwiCC v{version} est disponible",
		"session.notifications.viewChanges": "Voir les modifications",
		"session.speech.errors.cut": "L'audio s'est arrêté avant la fin",
		"session.speech.errors.gone": "L'audio n'est plus disponible",
		"session.speech.errors.identityRequired": "Une identité de résumé est obligatoire",
		"session.speech.errors.initializing": "La synthèse vocale native s'initialise. Réessayez.",
		"session.speech.errors.nativeUnavailable": "La synthèse vocale native est indisponible. Rouvrez cette page.",
		"session.speech.errors.noConfig": "Aucune configuration de synthèse vocale active",
		"session.speech.errors.refused": "Le navigateur a refusé de lire l'audio",
		"session.speech.errors.requestFailed": "Échec de la requête ({status})",
		"session.speech.errors.startFailed": "La synthèse vocale n'a pas pu démarrer. Rechargez la page et réessayez.",
		"session.speech.errors.summaryGone": "Le résumé n'est plus disponible",
		"session.speech.errors.unavailable": "La synthèse vocale est indisponible. Rechargez la page et réessayez.",
		"session.speech.errors.unreachable": "Impossible de joindre TwiCC",
		"settings.general.language.label": "Langue",
		"settings.notifications.sounds.beep": "Beep",
		"settings.notifications.sounds.bloop": "Bloop",
		"settings.notifications.sounds.chime": "Carillon",
		"settings.notifications.sounds.knock": "Toc-toc",
		"settings.notifications.sounds.ping": "Ping",
		"settings.notifications.sounds.pop": "Pop",
		"settings.notifications.sounds.ripple": "Ondulation",
		"settings.notifications.sounds.signal": "Signal",
		"settings.notifications.sounds.sweep": "Balayage",
		"settings.notifications.sounds.tink": "Tintement",
		"settings.notifications.targets.extraUsage": "Utilisation supplémentaire",
		"workspace.projectCount": "{count} projet | {count} projets"
	};
})), eg = /* @__PURE__ */ c({ default: () => Qh }), tg = o((() => {
	$h();
})), ng = /* @__PURE__ */ s(((e, t) => {
	(function(n, r) {
		typeof e == "object" && t !== void 0 ? t.exports = r(Ch()) : typeof define == "function" && define.amd ? define(["dayjs"], r) : (n = typeof globalThis < "u" ? globalThis : n || self).dayjs_locale_fr = r(n.dayjs);
	})(e, (function(e) {
		function t(e) {
			return e && typeof e == "object" && "default" in e ? e : { default: e };
		}
		var n = t(e), r = {
			name: "fr",
			weekdays: "dimanche_lundi_mardi_mercredi_jeudi_vendredi_samedi".split("_"),
			weekdaysShort: "dim._lun._mar._mer._jeu._ven._sam.".split("_"),
			weekdaysMin: "di_lu_ma_me_je_ve_sa".split("_"),
			months: "janvier_février_mars_avril_mai_juin_juillet_août_septembre_octobre_novembre_décembre".split("_"),
			monthsShort: "janv._févr._mars_avr._mai_juin_juil._août_sept._oct._nov._déc.".split("_"),
			weekStart: 1,
			yearStart: 4,
			formats: {
				LT: "HH:mm",
				LTS: "HH:mm:ss",
				L: "DD/MM/YYYY",
				LL: "D MMMM YYYY",
				LLL: "D MMMM YYYY HH:mm",
				LLLL: "dddd D MMMM YYYY HH:mm"
			},
			relativeTime: {
				future: "dans %s",
				past: "il y a %s",
				s: "quelques secondes",
				m: "une minute",
				mm: "%d minutes",
				h: "une heure",
				hh: "%d heures",
				d: "un jour",
				dd: "%d jours",
				M: "un mois",
				MM: "%d mois",
				y: "un an",
				yy: "%d ans"
			},
			ordinal: function(e) {
				return "" + e + (e === 1 ? "er" : "");
			}
		};
		return n.default.locale(r, null, !0), r;
	}));
})), rg = /* @__PURE__ */ c({ default: () => ag }), ig, ag, og = o((() => {
	Lh(), Ih(), ig = {
		$code: "fr",
		$name: "Français",
		$dir: "ltr",
		carousel: "Carrousel",
		clearEntry: "Effacer l'entrée",
		close: "Fermer",
		copied: "Copié",
		copy: "Copier",
		currentValue: "Valeur actuelle",
		decrement: "Diminuer",
		dropFileHere: "Drop file here or click to browse",
		dropFilesHere: "Drop files here or click to browse",
		error: "Erreur",
		goToSlide: (e, t) => `Aller \xE0 la diapositive ${e} de ${t}`,
		hidePassword: "Masquer le mot de passe",
		increment: "Augmenter",
		loading: "Chargement",
		nextSlide: "Diapositive suivante",
		numOptionsSelected: (e) => e === 0 ? "Aucune option sélectionnée" : e === 1 ? "1 option sélectionnée" : `${e} options s\xE9lectionn\xE9es`,
		pauseAnimation: "Suspendre l'animation",
		playAnimation: "Lire l'animation",
		previousSlide: "Diapositive précédente",
		progress: "Progrès",
		remove: "Retirer",
		resize: "Redimensionner",
		scrollableRegion: "Région défilante",
		scrollToEnd: "Faire défiler jusqu'à la fin",
		scrollToStart: "Faire défiler jusqu'au début",
		selectAColorFromTheScreen: "Sélectionnez une couleur à l'écran",
		showPassword: "Montrer le mot de passe",
		slideNum: (e) => `Diapositive ${e}`,
		toggleColorFormat: "Changer le format de couleur",
		zoomIn: "Zoomer",
		zoomOut: "Dézoomer"
	}, Th(ig), ag = ig;
})), sg, cg = o((() => {
	sg = {
		"android.browser.errors.applicationUnavailable": "Nenhum aplicativo pode abrir este link.",
		"android.browser.errors.browserUnavailable": "Nenhum navegador está disponível para abrir este link.",
		"android.browser.errors.certificate": "Não foi possível verificar o certificado HTTPS. Verifique o certificado do túnel e a data do seu telefone.",
		"android.browser.errors.engineStart": "{engine} não pôde iniciar. Verifique a instalação do mecanismo e reabra o TwiCC.",
		"android.browser.errors.httpStatus": "O servidor retornou HTTP {status}. Verifique seu túnel ou servidor e tente novamente.",
		"android.browser.errors.instanceRemoved": "Esta instância não está mais salva.",
		"android.browser.errors.linkUnsupported": "Este tipo de link não é compatível.",
		"android.browser.errors.pageBlocked": "Esta página não pode abrir no TwiCC. Tente novamente para voltar ao seu servidor.",
		"android.browser.errors.rendererStopped": "A página parou inesperadamente. Tente novamente para reabrir o TwiCC.",
		"android.browser.errors.sessionClosed": "A sessão do navegador está fechada.",
		"android.browser.errors.unreachable": "Não é possível acessar {name}. Verifique sua conexão e o túnel HTTPS e tente novamente.",
		"android.browser.errors.webviewProfiles": "Atualize o Android System WebView ou o Chrome para usar instâncias separadas.",
		"android.browser.menuDescription": "Menu do aplicativo Android para {name}",
		"android.browser.version": "TwiCC {version} · {engine}",
		"android.downloads.browserRequired": "Este download precisa de um navegador. Abra a página no navegador para salvar exportações blob ou data.",
		"android.downloads.errors.failed": "O download falhou. Verifique sua conexão e tente novamente.",
		"android.downloads.errors.saveUnavailable": "Não é possível salvar este download. Tente abrir a página no navegador.",
		"android.downloads.errors.startFailed": "O download não pôde iniciar. Tente abrir esta página no navegador.",
		"android.downloads.saved": "{filename} salvo em Downloads.",
		"android.downloads.saving": "Salvando {filename} em Downloads…",
		"android.downloads.started": "Download iniciado. Verifique a notificação de downloads do Android.",
		"android.files.errors.folderUnsupported": "O upload de pastas não está disponível. Selecione arquivos individuais.",
		"android.files.errors.pickerUnavailable": "Nenhum seletor de arquivos está disponível.",
		"android.files.errors.readFailed": "Não foi possível ler os arquivos selecionados. Tente novamente.",
		"android.instances.add": "Adicionar instância",
		"android.instances.addressHint": "Somente HTTPS. Um novo endereço exige um novo login.",
		"android.instances.addressLabel": "Endereço do servidor",
		"android.instances.editDescription": "Editar {name}",
		"android.instances.editTitle": "Editar instância",
		"android.instances.emptyBody": "Adicione o endereço do seu servidor TwiCC para começar.",
		"android.instances.emptyTitle": "Nenhuma instância ainda",
		"android.instances.errors.duplicate": "Este endereço de servidor já está salvo.",
		"android.instances.errors.httpsRequired": "Use um endereço HTTPS, como https://twicc.example.com.",
		"android.instances.errors.invalidAddress": "Digite um endereço HTTPS válido.",
		"android.instances.errors.invalidPort": "Digite um número de porta válido.",
		"android.instances.errors.originRequired": "Use o endereço do servidor sem credenciais, consulta ou fragmento.",
		"android.instances.errors.rootRequired": "Use o endereço raiz do servidor, sem caminho de página.",
		"android.instances.lastUsed": "Última usada",
		"android.instances.nameLabel": "Nome (opcional)",
		"android.instances.openDescription": "Abrir {name}, {address}",
		"android.instances.remove": "Remover",
		"android.instances.removeDescription": "Remover {name}",
		"android.instances.removeMessage": "Remova este endereço e solicite a exclusão do login e do armazenamento Web em cada mecanismo. O servidor permanece inalterado.",
		"android.instances.removeTitle": "Remover {name}?",
		"android.instances.saved": "Instâncias salvas",
		"android.instances.subtitle": "Conecte-se ao seu servidor TwiCC existente por um túnel HTTPS.",
		"android.instances.title": "TwiCC",
		"android.language.errors.changed": "O idioma do aplicativo mudou. Selecione o idioma novamente.",
		"android.language.errors.invalidRevision": "A solicitação de idioma do aplicativo é inválida. Recarregue esta página e tente novamente.",
		"android.language.errors.revisionExhausted": "O idioma do aplicativo não pode ser alterado.",
		"android.language.errors.saveFailed": "Não foi possível salvar o idioma do aplicativo. Tente novamente.",
		"android.language.errors.staleDocument": "Recarregue esta página antes de alterar o idioma do aplicativo.",
		"android.language.errors.unsupported": "Este idioma não está disponível no aplicativo Android. Atualize o aplicativo e tente novamente.",
		"android.language.errors.updateApp": "Atualize o aplicativo Android para sincronizar o idioma da interface.",
		"android.language.errors.updateServer": "Atualize este servidor TwiCC para sincronizar o idioma da interface.",
		"android.push.channels.attention": "Perguntas e aprovações",
		"android.push.channels.finished": "Trabalho concluído",
		"android.push.channels.peer": "Mensagens e solicitações de instâncias parceiras",
		"android.push.distributorLabel": "Notificações do TwiCC",
		"android.push.errors.updateApp": "As notificações do Android não estão disponíveis. Atualize o aplicativo Android e tente novamente.",
		"android.push.errors.updateServer": "Atualize este servidor TwiCC para usar notificações detalhadas do Android. Até lá, as notificações mostram uma mensagem genérica.",
		"android.push.extraUsageBody": "{sentence}\n{usage}",
		"android.push.finishedWithShells": "{finished} — {shells}",
		"android.push.genericBody": "Abra o TwiCC para ver esta notificação.",
		"android.push.genericTitle": "Notificação do TwiCC",
		"android.push.peerBody": "“{title}”\n{preview}",
		"android.push.peerBodyWithProject": "{message}\nProjeto: {project}",
		"android.push.peerBodyWithSession": "{message}\nSessão: {session}",
		"android.push.peerRequestBody": "{peer} quer parear com sua instância.\nEndereço: {address}",
		"android.push.projectWithParent": "{parent} › {project}",
		"android.push.soundTitle": "TwiCC — {sound}",
		"android.push.titleWithInstance": "{title} · {instance}",
		"android.share.addInstanceFirst": "Adicione primeiro uma instância do TwiCC.",
		"android.share.cancelled": "Compartilhamento cancelado.",
		"android.share.chooserTitle": "Compartilhar com qual TwiCC?",
		"android.share.errors.unknownShare": "Este compartilhamento não está mais disponível.",
		"android.share.errors.updateApp": "Atualize o aplicativo TwiCC para compartilhar arquivos.",
		"android.share.filesRejected": "Não foi possível compartilhar {count} arquivo. | Não foi possível compartilhar {count} arquivos.",
		"android.share.interrupted": "O compartilhamento foi interrompido. Compartilhe novamente.",
		"android.share.nothingToShare": "Nada para compartilhar.",
		"android.share.shareAgain": "Compartilhe novamente.",
		"android.share.textFailed": "Não foi possível compartilhar o texto.",
		"android.share.updateServer": "Atualize o servidor TwiCC para compartilhar arquivos.",
		"android.speech.batteryAdvice": "Você pode ouvir a linha do tempo sem alterar as configurações de bateria. O Android pode atrasar ou interromper a leitura em segundo plano ou com a tela apagada. Permita o uso irrestrito de bateria para o TwiCC para melhorar a escuta em segundo plano. Você pode alterar isso depois em Configurações do Android → Aplicativos → TwiCC → Bateria.\n\nContinue sem alterações para começar agora ou abra as configurações e ative a escuta novamente.",
		"android.speech.batteryTitle": "Escuta da linha do tempo e bateria",
		"android.speech.channel": "Leitura da linha do tempo",
		"android.speech.continueWithoutChanges": "Continuar sem alterações",
		"android.speech.errors.androidStopped": "O Android parou a leitura. Inicie-a novamente.",
		"android.speech.errors.audioEmpty": "O áudio TTS está vazio",
		"android.speech.errors.audioFormat": "Formato de áudio de leitura não compatível",
		"android.speech.errors.audioRequest": "A solicitação TTS falhou ({status})",
		"android.speech.errors.audioStorage": "Não foi possível salvar o áudio de leitura neste dispositivo",
		"android.speech.errors.batteryChoiceRequired": "Escolha como continuar no diálogo de orientação sobre bateria.",
		"android.speech.errors.changeFailed": "Não foi possível alterar a reprodução da leitura. Recarregue a página e tente novamente.",
		"android.speech.errors.cookieSupport": "A leitura nativa exige um WebView com suporte a GET_COOKIE_INFO. Atualize o Android System WebView.",
		"android.speech.errors.credentialsUnavailable": "Reabra esta instância e inicie a leitura novamente.",
		"android.speech.errors.failed": "A leitura falhou",
		"android.speech.errors.generationFailed": "A geração da leitura falhou",
		"android.speech.errors.instanceChanged": "A instância ativa mudou.",
		"android.speech.errors.instanceClosed": "A instância ativa foi fechada. Inicie a leitura novamente para continuar.",
		"android.speech.errors.instanceRequired": "Abra uma instância salva antes de iniciar a leitura.",
		"android.speech.errors.interrupted": "A reprodução de áudio foi interrompida.",
		"android.speech.errors.playbackChanged": "A reprodução da leitura mudou. Tente novamente.",
		"android.speech.errors.playbackFailed": "A reprodução de áudio não pôde iniciar.",
		"android.speech.errors.retryPlayback": "Não foi possível acessar o TwiCC. Inicie a reprodução novamente.",
		"android.speech.errors.staleDocument": "Recarregue esta página e tente a leitura novamente.",
		"android.speech.errors.staleSession": "Esta notificação pertence a uma sessão de leitura anterior.",
		"android.speech.errors.stopping": "A leitura está parando. Aguarde um momento e tente novamente.",
		"android.speech.errors.updateRequired": "A leitura não está disponível. Atualize o aplicativo Android e tente novamente.",
		"android.speech.errors.visibleRequired": "Abra o TwiCC antes de iniciar a leitura.",
		"android.speech.notificationTitle": "{name} · Leitura",
		"android.speech.notificationsRequired": "Ative as notificações de leitura para usar Pular e Parar tudo em segundo plano. Depois, inicie a leitura novamente.",
		"android.speech.openSettings": "Abrir Configurações",
		"android.speech.pauseTimeline": "Pausar",
		"android.speech.preparing": "Preparando",
		"android.speech.reading": "Lendo",
		"android.speech.reconnecting": "Reconectando",
		"android.speech.recoveryAnnouncement": "Conexão restabelecida. As mensagens recebidas durante a interrupção não serão lidas. A leitura automática será retomada.",
		"android.speech.resumeTimeline": "Retomar",
		"android.speech.settingsTitle": "Configurações de leitura necessárias",
		"android.speech.skip": "Pular",
		"android.speech.stopAll": "Parar",
		"android.speech.stopping": "Parando",
		"android.speech.timelinePaused": "Leitura da linha do tempo pausada",
		"android.speech.waiting": "Aguardando",
		"backend.tts.adaptationStopped": "A adaptação do texto parou antes do fim",
		"backend.tts.apiKeyRequired": "TWICC_OPENROUTER_API_KEY não está definida. Adicione-a a {path} e reinicie o TwiCC.",
		"backend.tts.audioCut": "O áudio parou antes do fim",
		"backend.tts.audioExpired": "O áudio expirou antes da reprodução",
		"backend.tts.audioGone": "O áudio não está mais disponível",
		"backend.tts.authenticationExpired": "A autenticação expirou. Abra o TwiCC e entre novamente.",
		"backend.tts.catchupIncomplete": "Algumas mensagens não puderam ser carregadas. Ative a leitura da linha do tempo novamente.",
		"backend.tts.chooseMp3": "A saída do script parece MP3: escolha MP3",
		"backend.tts.chooseWav": "A saída do script parece WAV: escolha WAV",
		"backend.tts.commandMissing": "Esta configuração de script não tem comando",
		"backend.tts.configMatches": "'config_id' deve ser igual a 'script_id'",
		"backend.tts.configNotSaved": "Esta configuração ainda não está salva: tente novamente",
		"backend.tts.configNotValidated": "Esta configuração de script não está validada: teste-a novamente nas configurações",
		"backend.tts.configurationUnavailable": "A leitura em voz alta não está disponível. Verifique a configuração ativa.",
		"backend.tts.failed": "Falha na leitura em voz alta",
		"backend.tts.fieldString": "'{field}' deve ser uma string",
		"backend.tts.flacUnsupported": "A saída do script parece áudio FLAC, que o TwiCC não reproduz",
		"backend.tts.formatChoices": "'response_format' deve ser um dos seguintes: {choices}",
		"backend.tts.invalidCommand": "Não foi possível iniciar a leitura em voz alta. Recarregue a página e tente novamente.",
		"backend.tts.modelRequired": "'model' deve ser uma string não vazia",
		"backend.tts.mp4Unsupported": "A saída do script parece áudio MP4, que o TwiCC não reproduz",
		"backend.tts.noAudio": "O script não forneceu áudio",
		"backend.tts.notMp3": "A saída do script não é MP3",
		"backend.tts.notWav": "A saída do script não é WAV",
		"backend.tts.nothingToRead": "Não há nada para ler em voz alta neste texto",
		"backend.tts.oggUnsupported": "A saída do script parece áudio Ogg, que o TwiCC não reproduz",
		"backend.tts.openrouterStatus": "O OpenRouter retornou HTTP {status}",
		"backend.tts.openrouterTimeout": "O OpenRouter não respondeu a tempo",
		"backend.tts.openrouterUnreachable": "Não foi possível acessar o OpenRouter",
		"backend.tts.originChoices": "'origin' deve ser um dos seguintes: {choices}",
		"backend.tts.partFormatChanged": "O formato de áudio mudou entre duas partes do texto",
		"backend.tts.pcmRateRequired": "Esta configuração de script requer uma taxa de amostragem para PCM",
		"backend.tts.provider400Hint": "O provedor retornou 400. Verifique o modelo, a voz, o formato e o tamanho do texto.",
		"backend.tts.scopeUnavailable": "A leitura da linha do tempo parou. Escolha outra linha do tempo.",
		"backend.tts.scriptAudioLarge": "O áudio do script é muito grande",
		"backend.tts.scriptExit": "O script falhou (status de saída {status})",
		"backend.tts.scriptId": "'script_id' deve ser uma string não vazia",
		"backend.tts.scriptMissing": "Esta configuração de script não existe",
		"backend.tts.scriptOutputPath": "A saída do script não é um caminho absoluto único",
		"backend.tts.scriptPathReused": "O script retornou o mesmo caminho duas vezes",
		"backend.tts.scriptSignal": "O script foi parado pelo sinal {signal}",
		"backend.tts.scriptStalled": "O script parou de enviar áudio",
		"backend.tts.scriptStart": "O script não pôde iniciar",
		"backend.tts.scriptUnreadable": "Não é possível ler o arquivo de áudio retornado pelo script",
		"backend.tts.sessionLost": "A leitura em voz alta foi parada. Inicie a reprodução ou ative a leitura da linha do tempo novamente.",
		"backend.tts.speedNumber": "'speed' deve ser um número positivo finito",
		"backend.tts.stopped": "Leitura em voz alta parada",
		"backend.tts.summaryChanged": "O resumo salvo mudou. Atualize-o antes de ler.",
		"backend.tts.summaryFingerprint": "'summary_result_hash' deve ser a impressão digital do resultado salvo",
		"backend.tts.summaryGone": "O resumo não está mais disponível",
		"backend.tts.summaryHandle": "'summary_id' deve ser um identificador não vazio",
		"backend.tts.summaryHashRequiresSaved": "'summary_result_hash' requer 'saved_summary_id'",
		"backend.tts.summaryReference": "Um resumo requer exatamente uma referência, sem texto ou teste de configuração",
		"backend.tts.summarySavedGone": "O resumo salvo não está mais disponível",
		"backend.tts.summarySavedId": "'saved_summary_id' deve ser um número inteiro positivo",
		"backend.tts.summaryStopped": "O resumo parou antes do fim",
		"backend.tts.textRequired": "'text' deve ser uma string não vazia",
		"backend.tts.textTooLong": "O texto é muito longo para enviar",
		"backend.tts.wav16bit": "O WAV do script não é PCM de 16 bits",
		"backend.tts.wavFormat": "O WAV do script tem uma taxa de amostragem ou um número de canais incompatível",
		"common.actions.cancel": "Cancelar",
		"common.actions.ok": "OK",
		"common.actions.retry": "Tentar novamente",
		"common.actions.save": "Salvar",
		"common.android.errors.actionFailed": "Não foi possível concluir esta ação. Recarregue esta página e tente novamente.",
		"common.android.errors.closed": "A conexão com o aplicativo Android foi encerrada. Recarregue esta página e tente novamente.",
		"common.android.errors.invalidNotification": "Destino de notificação inválido.",
		"common.android.errors.speechPreparing": "A leitura em voz alta está sendo preparada. Tente novamente em instantes.",
		"common.android.errors.tooLarge": "Esta ação contém dados demais. Tente uma seleção menor.",
		"common.android.errors.unreachable": "Não foi possível contatar o aplicativo Android. Recarregue esta página e tente novamente.",
		"common.labels.unknown": "Desconhecido",
		"common.sessionCount": "{count} sessão | {count} sessões",
		"composer.status.startingProvider": "Iniciando processo do {provider}...",
		"navigation.android.active": "Ativa",
		"navigation.android.browser": "Abrir no navegador",
		"navigation.android.copyUrl": "Copiar URL atual",
		"navigation.android.forceRefresh": "Recarregar página (sem cache)",
		"navigation.android.manage": "Gerenciar instâncias",
		"navigation.android.menu": "Menu do aplicativo Android",
		"navigation.android.refresh": "Atualizar",
		"navigation.android.refreshHint": "Recarregue esta página sem usar o cache de recursos. Seu login e suas preferências permanecem salvos. Textos não salvos podem ser perdidos.",
		"navigation.android.refreshQuestion": "Forçar atualização?",
		"navigation.android.reload": "Recarregar página",
		"navigation.android.serverHome": "Página inicial do servidor",
		"navigation.android.unsupportedState": "Estado do aplicativo Android não compatível.",
		"navigation.android.urlCopied": "URL copiada",
		"peer.toast.unnamedInstance": "Uma instância",
		"project.projectless.sessions": "Sessões sem projeto",
		"session.notifications.activityTimeout": "{provider} parou: sem atividade por 3 horas",
		"session.notifications.agentStoppedBeforeAck": "O agente parou antes de confirmar o recebimento da sua mensagem.",
		"session.notifications.approval": "🖐️ {provider} precisa da sua aprovação",
		"session.notifications.attention": "{provider} precisa da sua atenção",
		"session.notifications.body": "Projeto: {project}\nSessão: {session}",
		"session.notifications.creditsRemaining": "{count} crédito restante. | {count} créditos restantes.",
		"session.notifications.creditsUsed": "{used} crédito usado. | {used} créditos usados.",
		"session.notifications.creditsUsedOf": "{used} de {limit} crédito usado. | {used} de {limit} créditos usados.",
		"session.notifications.enabledLabel": "Notificações ativadas",
		"session.notifications.errors.update": "Falha ao atualizar notificações da sessão",
		"session.notifications.extraUsageSentence": "{provider} está consumindo seus créditos de uso extra, cobrados além do seu plano.",
		"session.notifications.extraUsageTitle": "{provider} — Uso extra iniciado",
		"session.notifications.finished": "{provider} concluiu o trabalho",
		"session.notifications.instance": "uma instância",
		"session.notifications.invalidTitle": "Título inválido",
		"session.notifications.invalidTitleDetail": "Título de sessão inválido: {error}",
		"session.notifications.invalidTitleUnknown": "Título de sessão inválido: Erro desconhecido",
		"session.notifications.moneyUsed": "{used} {currency} usados.",
		"session.notifications.moneyUsedOf": "{used} de {limit} {currency} usados.",
		"session.notifications.mute": "Silenciar",
		"session.notifications.muteTooltip": "Notificações ativadas — clique para silenciar a notificação de conclusão e deixar de marcar esta sessão como não lida",
		"session.notifications.mutedLabel": "Silenciada",
		"session.notifications.notConnected": "Sem conexão",
		"session.notifications.peerAccepted": "\"{peer}\" aceitou sua solicitação de pareamento",
		"session.notifications.peerDelivered": "Sua mensagem{title} para \"{peer}\" foi entregue",
		"session.notifications.peerDone": "\"{peer}\" marcou sua mensagem{title} como concluída",
		"session.notifications.peerMessage": "Mensagem de {peer}",
		"session.notifications.peerRefused": "Sua mensagem{title} para \"{peer}\" foi recusada",
		"session.notifications.peerReply": "Resposta de {peer}",
		"session.notifications.peerRequest": "Solicitação de pareamento",
		"session.notifications.peerRequestFrom": "Solicitação de pareamento de {peer}",
		"session.notifications.peerVerification": "\"{peer}\" aceitou sua solicitação — conclua a verificação do código para ativar",
		"session.notifications.providerDisabled": "Não é possível enviar para {provider}: ele está desativado. Ative-o em Configurações → Provedores.",
		"session.notifications.question": "🖐️ {provider} tem uma pergunta para você",
		"session.notifications.settingsInvalid": "Um valor das configurações é inválido.",
		"session.notifications.shells": "{count} shell em segundo plano ainda em execução | {count} shells em segundo plano ainda em execução",
		"session.notifications.startTimeout": "{provider} parou: não iniciou em 1 minuto",
		"session.notifications.terminated": "{provider} encerrou devido a um erro",
		"session.notifications.turnFinished": "{provider} concluiu o turno",
		"session.notifications.unknownError": "Erro desconhecido",
		"session.notifications.unmuteTooltip": "Silenciada — clique para restaurar a notificação de conclusão e a marcação de não lida",
		"session.notifications.updateAvailable": "TwiCC v{version} está disponível",
		"session.notifications.viewChanges": "Ver alterações",
		"session.speech.errors.cut": "O áudio parou antes do fim",
		"session.speech.errors.gone": "O áudio não está mais disponível",
		"session.speech.errors.identityRequired": "É necessária uma identificação do resumo",
		"session.speech.errors.initializing": "A leitura em voz alta nativa está sendo iniciada. Tente novamente.",
		"session.speech.errors.nativeUnavailable": "A leitura em voz alta nativa está indisponível. Abra esta página novamente.",
		"session.speech.errors.noConfig": "Nenhuma configuração de leitura em voz alta está ativa",
		"session.speech.errors.refused": "O navegador recusou a reprodução do áudio",
		"session.speech.errors.requestFailed": "A solicitação falhou ({status})",
		"session.speech.errors.startFailed": "Não foi possível iniciar a leitura em voz alta. Recarregue a página e tente novamente.",
		"session.speech.errors.summaryGone": "O resumo não está mais disponível",
		"session.speech.errors.unavailable": "A leitura em voz alta está indisponível. Recarregue a página e tente novamente.",
		"session.speech.errors.unreachable": "Não foi possível contatar o TwiCC",
		"settings.general.language.label": "Idioma",
		"settings.notifications.sounds.beep": "Bipe",
		"settings.notifications.sounds.bloop": "Bolha",
		"settings.notifications.sounds.chime": "Sino",
		"settings.notifications.sounds.knock": "Batida",
		"settings.notifications.sounds.ping": "Ping",
		"settings.notifications.sounds.pop": "Estalo",
		"settings.notifications.sounds.ripple": "Ondulação",
		"settings.notifications.sounds.signal": "Sinal",
		"settings.notifications.sounds.sweep": "Varredura",
		"settings.notifications.sounds.tink": "Tilintar",
		"settings.notifications.targets.extraUsage": "Uso extra",
		"workspace.projectCount": "{count} projeto | {count} projetos"
	};
})), lg = /* @__PURE__ */ c({ default: () => sg }), ug = o((() => {
	cg();
})), dg = /* @__PURE__ */ s(((e, t) => {
	(function(n, r) {
		typeof e == "object" && t !== void 0 ? t.exports = r(Ch()) : typeof define == "function" && define.amd ? define(["dayjs"], r) : (n = typeof globalThis < "u" ? globalThis : n || self).dayjs_locale_pt_br = r(n.dayjs);
	})(e, (function(e) {
		function t(e) {
			return e && typeof e == "object" && "default" in e ? e : { default: e };
		}
		var n = t(e), r = {
			name: "pt-br",
			weekdays: "domingo_segunda-feira_terça-feira_quarta-feira_quinta-feira_sexta-feira_sábado".split("_"),
			weekdaysShort: "dom_seg_ter_qua_qui_sex_sáb".split("_"),
			weekdaysMin: "Do_2ª_3ª_4ª_5ª_6ª_Sá".split("_"),
			months: "janeiro_fevereiro_março_abril_maio_junho_julho_agosto_setembro_outubro_novembro_dezembro".split("_"),
			monthsShort: "jan_fev_mar_abr_mai_jun_jul_ago_set_out_nov_dez".split("_"),
			ordinal: function(e) {
				return e + "º";
			},
			formats: {
				LT: "HH:mm",
				LTS: "HH:mm:ss",
				L: "DD/MM/YYYY",
				LL: "D [de] MMMM [de] YYYY",
				LLL: "D [de] MMMM [de] YYYY [às] HH:mm",
				LLLL: "dddd, D [de] MMMM [de] YYYY [às] HH:mm"
			},
			relativeTime: {
				future: "em %s",
				past: "há %s",
				s: "poucos segundos",
				m: "um minuto",
				mm: "%d minutos",
				h: "uma hora",
				hh: "%d horas",
				d: "um dia",
				dd: "%d dias",
				M: "um mês",
				MM: "%d meses",
				y: "um ano",
				yy: "%d anos"
			}
		};
		return n.default.locale(r, null, !0), r;
	}));
})), fg = /* @__PURE__ */ c({ default: () => mg }), pg, mg, hg = o((() => {
	Lh(), Ih(), pg = {
		$code: "pt",
		$name: "Português",
		$dir: "ltr",
		carousel: "Carrossel",
		clearEntry: "Limpar entrada",
		close: "Fechar",
		copied: "Copiado",
		copy: "Copiar",
		currentValue: "Valor atual",
		decrement: "Diminuir",
		dropFileHere: "Drop file here or click to browse",
		dropFilesHere: "Drop files here or click to browse",
		error: "Erro",
		goToSlide: (e, t) => `V\xE1 para o slide ${e} de ${t}`,
		hidePassword: "Esconder a senha",
		increment: "Aumentar",
		loading: "Carregando",
		nextSlide: "Próximo slide",
		numOptionsSelected: (e) => e === 0 ? "Nenhuma opção selecionada" : e === 1 ? "1 opção selecionada" : `${e} op\xE7\xF5es selecionadas`,
		pauseAnimation: "Pausar animação",
		playAnimation: "Reproduzir animação",
		previousSlide: "Slide anterior",
		progress: "Progresso",
		remove: "Remover",
		resize: "Mudar o tamanho",
		scrollableRegion: "Região rolável",
		scrollToEnd: "Rolar até o final",
		scrollToStart: "Rolar até o início",
		selectAColorFromTheScreen: "Selecionar uma cor da tela",
		showPassword: "Mostrar senha",
		slideNum: (e) => `Slide ${e}`,
		toggleColorFormat: "Trocar o formato de cor",
		zoomIn: "Aumentar zoom",
		zoomOut: "Diminuir zoom"
	}, Th(pg), mg = pg;
})), gg, _g = o((() => {
	gg = {
		"activity.graph.averageCostPerSession": "세션당 평균 비용: {value}",
		"activity.graph.averageCostPerTurn": "턴당 평균 비용: {value}",
		"activity.graph.averageTurnsPerSession": "세션당 평균 턴: {value}",
		"activity.graph.graph": "그래프",
		"activity.graph.heatmap": "히트맵",
		"activity.graph.legend.cost": "비용",
		"activity.graph.legend.sessions": "세션",
		"activity.graph.legend.turns": "메시지 턴",
		"activity.graph.noCost": "비용 없음",
		"activity.graph.period.day": "일 단위",
		"activity.graph.period.month": "월 단위",
		"activity.graph.period.quarter": "분기 단위",
		"activity.graph.period.week": "주 단위",
		"activity.graph.quarterLabel": "{year}년 {quarter}분기",
		"activity.graph.sessionCount": "{count}개 세션",
		"activity.graph.turnCount": "{count}개 메시지 턴",
		"activity.heatmap.less": "적음",
		"activity.heatmap.more": "많음",
		"activity.heatmap.sessionsOn": "{date}에 생성된 세션 {count}개",
		"activity.noData": "활동 데이터 없음",
		"activity.overview.averageCostPerSession": "세션당 평균 비용",
		"activity.overview.averageCostPerTurn": "턴당 평균 비용",
		"activity.overview.averageTurnsPerSession": "세션당 평균 턴",
		"activity.overview.messageTurnsLabel": "메시지 턴",
		"activity.overview.noDataFor": "{period} 데이터 없음",
		"activity.overview.notAvailable": "N/A",
		"activity.overview.period": "기간",
		"activity.overview.sessionsCreated": "생성된 세션",
		"activity.overview.totalCost": "총 비용",
		"activity.periods.allTime": "전체 기간",
		"activity.periods.currentDay": "오늘",
		"activity.periods.daily": "일별",
		"activity.periods.monthly": "월별",
		"activity.periods.previousMonth": "지난 30일 기간",
		"activity.periods.previousWeek": "지난 7일 기간",
		"activity.periods.rollingMonth": "최근 30일",
		"activity.periods.rollingWeek": "최근 7일",
		"activity.periods.total": "합계",
		"activity.periods.weekly": "주별",
		"activity.periods.yesterday": "어제",
		"activity.ranges.day": "일",
		"activity.ranges.month": "월",
		"activity.ranges.quarter": "분기",
		"activity.ranges.week": "주",
		"activity.trend.down": "감소",
		"activity.trend.up": "증가",
		"activity.graph.quarterTick": "{quarter}분기",
		"activity.split.title.daily": "공급자별 세션 · 오늘",
		"activity.split.title.weekly": "공급자별 세션 · 최근 7일",
		"activity.split.title.monthly": "공급자별 세션 · 최근 30일",
		"activity.split.title.total": "공급자별 세션 · 전체 기간",
		"activity.history.title": "기록",
		"activity.history.view": "보기",
		"activity.history.metric": "지표",
		"activity.history.granularity": "집계 단위",
		"activity.history.rangeLabel": "기간",
		"activity.history.range.7": "지난 1주",
		"activity.history.range.30": "지난 1개월",
		"activity.history.range.91": "지난 3개월",
		"activity.history.range.182": "지난 6개월",
		"activity.history.range.365": "지난 12개월",
		"activity.history.rangeShort.7": "1주",
		"activity.history.rangeShort.30": "1개월",
		"activity.history.rangeShort.91": "3개월",
		"activity.history.rangeShort.182": "6개월",
		"activity.history.rangeShort.365": "1년",
		"activity.insights.streak": "현재 연속 기록",
		"activity.insights.streakShort": "연속",
		"activity.insights.days": "활동일",
		"activity.insights.bestStreak": "최고: {count}일",
		"activity.insights.busiestWeekday": "가장 활발한 요일",
		"activity.insights.busiestWeekdayShort": "요일 1위",
		"activity.insights.sessionsPerDay": "하루 {value}개 세션",
		"activity.insights.turnsPerDay": "하루 {value}턴",
		"activity.insights.perDay": "하루 {value}",
		"activity.insights.weekdayCaption": "{day} · 52주 동안 하루 평균",
		"activity.insights.recordDay": "최고 기록일",
		"activity.insights.recordDayShort": "최고 기록",
		"activity.insights.recordSummarySessions": "세션 {count}개 · 평균의 {factor}배",
		"activity.insights.recordSummaryTurns": "턴 {count}개 · 평균의 {factor}배",
		"activity.insights.recordSummaryCost": "{amount} · 평균의 {factor}배",
		"activity.insights.todayDate": "{date} (오늘)",
		"agentSettings.agent": "에이전트",
		"agentSettings.claude.contextForced": "1M으로 강제 적용: 컨텍스트 사용량이 200K의 85%를 초과했습니다.",
		"agentSettings.claude.contextUnavailable": "이 모델 버전에서는 1M을 사용할 수 없습니다.",
		"agentSettings.claude.fastDescription": "더 빠른 생성이며 추가 사용량 크레딧으로 청구됩니다. 토큰을 2배(4.8 이전에는 6배) 사용합니다.",
		"agentSettings.claude.fastUnavailable": "빠른 모드는 지원되는 Opus 버전에서만 사용할 수 있습니다.",
		"agentSettings.claude.statusTooltip": "Anthropic 측의 Claude Code 상태",
		"agentSettings.claude.thinkingRequired": "이 모델에서는 항상 켜져 있으며 사고를 끌 수 없습니다.",
		"agentSettings.claude.usageLink": "claude.ai에서 사용량 보기",
		"agentSettings.codex.contextHelp": "모델에 따라 고정됩니다. GPT-6.1 Sol, GPT-6.1 Terra, GPT-6.2 Sol은 500K, 다른 Codex 모델은 272K입니다.",
		"agentSettings.codex.fastDescription": "더 빠른 생성 — 모든 Astra 모델과 GPT-6.1 및 GPT-6.2 Sol에서는 2배, 다른 모델에서는 1.5배입니다. 크레딧은 2.5배로 사용합니다.",
		"agentSettings.codex.fastUnavailable": "이 모델에서는 빠른 모드를 사용할 수 없습니다.",
		"agentSettings.codex.fixedContext": "컨텍스트 창은 모델에 따라 고정됩니다.",
		"agentSettings.codex.statusTooltip": "OpenAI 측의 Codex 상태",
		"agentSettings.codex.usageLink": "chatgpt.com에서 사용량 보기",
		"agentSettings.disabled": "사용 안 함",
		"agentSettings.effort.high": "높음",
		"agentSettings.effort.highDisplay": "높은 추론 강도",
		"agentSettings.effort.low": "낮음",
		"agentSettings.effort.lowDisplay": "낮은 추론 강도",
		"agentSettings.effort.max": "최대",
		"agentSettings.effort.maxDisplay": "최대 추론 강도",
		"agentSettings.effort.medium": "중간",
		"agentSettings.effort.mediumDisplay": "중간 추론 강도",
		"agentSettings.effort.xhigh": "매우 높음",
		"agentSettings.effort.xhighDisplay": "매우 높은 추론 강도",
		"agentSettings.enabled": "사용",
		"agentSettings.fields.chrome": "Claude 내장 Chrome MCP",
		"agentSettings.fields.context": "컨텍스트",
		"agentSettings.fields.effort": "추론 강도",
		"agentSettings.fields.fast": "빠른 모드",
		"agentSettings.fields.model": "모델",
		"agentSettings.fields.permission": "권한",
		"agentSettings.fields.thinking": "사고",
		"agentSettings.fields.untrustedPermission": "권한 (신뢰하지 않음)",
		"agentSettings.idle.message": "{label}이(가) 현재 작업을 마치면 변경 사항이 적용되고 메시지가 전송됩니다.",
		"agentSettings.idle.settings": "{label}이(가) 현재 작업을 마치면 새 설정이 적용됩니다.",
		"agentSettings.model.fallback": "{model}을(를) 더 이상 사용할 수 없습니다. {fallback}(으)로 대체합니다.",
		"agentSettings.model.latest": "{model} (최신: {version})",
		"agentSettings.model.unavailable": "{label} (사용할 수 없음)",
		"agentSettings.model.until": "{model} ({date}까지)",
		"agentSettings.permission.acceptEdits": "편집 수락",
		"agentSettings.permission.acceptEditsDescription": "파일 편집 권한을 자동으로 수락합니다.",
		"agentSettings.permission.auto": "자동",
		"agentSettings.permission.autoDescription": "도구를 자동 승인하며, 안전 검사로 위험한 작업을 차단합니다.",
		"agentSettings.permission.autonomous": "자율",
		"agentSettings.permission.autonomousDescription": "프로젝트 안에서는 쓰기를 허용하고, 프로젝트 밖으로 나가는 요청은 거부합니다.",
		"agentSettings.permission.autoReview": "자동 검토",
		"agentSettings.permission.autoReviewDescription": "프로젝트 안에서는 쓰기를 허용하고, 프로젝트 밖으로 나가는 요청은 자동으로 검토합니다.",
		"agentSettings.permission.bypass": "권한 우회",
		"agentSettings.permission.bypassDescription": "모든 권한 확인을 건너뜁니다.",
		"agentSettings.permission.clamped": "신뢰하지 않는 프로젝트이므로 {label}(으)로 제한됩니다.",
		"agentSettings.permission.clampedSession": "신뢰하지 않는 세션이므로 {label}(으)로 제한됩니다.",
		"agentSettings.permission.codexAutoDescription": "프로젝트 안에서는 자유롭게 쓰기를 허용하고, 프로젝트 밖으로 나갈 때는 확인합니다.",
		"agentSettings.permission.default": "기본",
		"agentSettings.permission.defaultDescription": "각 도구를 처음 사용할 때 권한을 확인합니다.",
		"agentSettings.permission.dontAsk": "묻지 않음",
		"agentSettings.permission.dontAskDescription": "권한 규칙으로 미리 승인되지 않은 도구는 자동으로 거부합니다.",
		"agentSettings.permission.plan": "계획",
		"agentSettings.permission.planDescription": "읽기 전용: Claude가 파일을 분석할 수는 있지만 수정할 수는 없습니다.",
		"agentSettings.permission.readOnly": "읽기 전용",
		"agentSettings.permission.readOnlyDescription": "읽기 전용입니다. 쓰기에는 확인이 필요합니다.",
		"agentSettings.permission.strict": "엄격",
		"agentSettings.permission.strictDescription": "읽기 전용입니다. 쓰기는 확인 없이 조용히 거부됩니다.",
		"agentSettings.permission.yoloDescription": "제한이 없습니다.",
		"agentSettings.startup.idle.cron": "설정을 적용하기 위해 {label} 프로세스를 정지한 뒤 다시 시작하여 현재 cron 작업을 재개합니다.",
		"agentSettings.startup.idle.cronMessage": "설정을 적용하기 위해 {label} 프로세스를 정지한 뒤 다시 시작하여 현재 cron 작업을 재개하며, 그다음 메시지가 전송됩니다.",
		"agentSettings.startup.idle.message": "설정을 적용하기 위해 {label} 프로세스를 정지합니다. 프로세스가 다시 시작된 후 메시지가 전송됩니다.",
		"agentSettings.startup.idle.nextMessage": "설정을 적용하기 위해 {label} 프로세스를 정지합니다. 다음 메시지를 보내면 세션이 재개됩니다.",
		"agentSettings.startup.working.cron": "{label}이(가) 현재 작업을 마치면 설정을 적용하기 위해 {label} 프로세스를 정지한 뒤 다시 시작하여 현재 cron 작업을 재개합니다.",
		"agentSettings.startup.working.cronMessage": "{label}이(가) 현재 작업을 마치면 설정을 적용하기 위해 {label} 프로세스를 정지한 뒤 다시 시작하여 현재 cron 작업을 재개하며, 그다음 메시지가 전송됩니다.",
		"agentSettings.startup.working.message": "{label}이(가) 현재 작업을 마치면 설정을 적용하기 위해 {label} 프로세스를 정지합니다. 프로세스가 다시 시작된 후 메시지가 전송됩니다.",
		"agentSettings.startup.working.nextMessage": "{label}이(가) 현재 작업을 마치면 설정을 적용하기 위해 {label} 프로세스를 정지합니다. 다음 메시지를 보내면 세션이 재개됩니다.",
		"agentSettings.status.degraded": "성능 저하",
		"agentSettings.status.maintenance": "점검 중",
		"agentSettings.status.majorOutage": "심각한 장애",
		"agentSettings.status.operational": "정상",
		"agentSettings.status.partialOutage": "부분 장애",
		"agentSettings.summary.chromeMcp": "Chrome MCP",
		"agentSettings.summary.fastMode": "빠른 모드",
		"agentSettings.summary.noChromeMcp": "Chrome MCP 없음",
		"agentSettings.summary.noFastMode": "빠른 모드 없음",
		"agentSettings.summary.noThinking": "사고 없음",
		"agentSettings.summary.thinking": "사고",
		"agentSettings.summary.untrusted": "{label} (신뢰하지 않음)",
		"agentSettings.summary.untrustedUnavailable": "신뢰하지 않는 프로젝트에서는 사용할 수 없습니다.",
		"agentSettings.summary.untrustedSessionUnavailable": "신뢰하지 않는 세션에서는 사용할 수 없습니다.",
		"agentSettings.thinking.adaptive": "적응형",
		"app.connectingToServer": "서버에 연결하는 중...",
		"app.connection.away": "WebSocket: 연결됨 (자리 비움)",
		"app.connection.connected": "WebSocket: 연결됨",
		"app.connection.connecting": "WebSocket: 연결 중...",
		"app.connection.disconnected": "WebSocket: 연결 끊김",
		"app.connection.disconnecting": "WebSocket: 연결 해제 중...",
		"app.startup.buildingSearchIndex": "검색 인덱스 작성 중",
		"app.startup.computeProgress": "세션 인덱싱 중: {percent}%",
		"app.startup.indexingHint": "최근 세션부터 먼저 인덱싱되며, 이미 탐색할 수 있습니다.",
		"app.startup.indexingSessions": "세션 데이터 인덱싱 중",
		"app.startup.searchHint": "지금도 검색할 수 있으며, 인덱싱이 진행되면 결과가 더 완전해집니다.",
		"app.startup.searchProgress": "검색 인덱스 작성 중: {percent}%",
		"app.startup.syncHint": "다음 단계에서 인덱싱이 시작되면 세션을 사용할 수 있습니다.",
		"app.startup.syncing": "디스크에서 세션 데이터 동기화 중",
		"app.startup.syncProgress": "세션 동기화 중: {percent}%",
		"app.updatedReloading": "TwiCC가 업데이트되었습니다. 다시 로드하는 중…",
		"artifacts.bookmarks.actions": "아티팩트 작업",
		"artifacts.bookmarks.addTooltip": "이 아티팩트 북마크",
		"artifacts.bookmarks.bookmark": "북마크",
		"artifacts.bookmarks.compactView": "간략 보기",
		"artifacts.bookmarks.createTitle": "아티팩트 북마크",
		"artifacts.bookmarks.edit": "편집…",
		"artifacts.bookmarks.emptyScope": "이 범위에 북마크한 아티팩트가 없습니다. 세션의 아티팩트 탭에서 아티팩트를 북마크하십시오.",
		"artifacts.bookmarks.errors.create": "아티팩트를 북마크하지 못했습니다.",
		"artifacts.bookmarks.errors.nameRequired": "이름은 필수입니다.",
		"artifacts.bookmarks.errors.remove": "북마크를 제거하지 못했습니다.",
		"artifacts.bookmarks.errors.save": "북마크를 저장하지 못했습니다.",
		"artifacts.bookmarks.filter": "아티팩트 필터...",
		"artifacts.bookmarks.marked": "북마크함",
		"artifacts.bookmarks.markedAll": "모든 범위에 북마크됨",
		"artifacts.bookmarks.markedProject": "프로젝트에 북마크됨",
		"artifacts.bookmarks.markedWorkspace": "워크스페이스에 북마크됨",
		"artifacts.bookmarks.namePlaceholder": "북마크 이름",
		"artifacts.bookmarks.noFilterMatches": "이 범위에서 필터와 일치하는 아티팩트가 없습니다.",
		"artifacts.bookmarks.noMatches": "일치하는 북마크 아티팩트가 없습니다.",
		"artifacts.bookmarks.openInList": "아티팩트 목록에서 열기",
		"artifacts.bookmarks.openInSession": "세션에서 열기",
		"artifacts.bookmarks.options": "아티팩트 목록 옵션",
		"artifacts.bookmarks.remove": "북마크 제거",
		"artifacts.bookmarks.removeAction": "제거",
		"artifacts.bookmarks.scope": "범위",
		"artifacts.bookmarks.scopeAll": "모든 범위에 북마크",
		"artifacts.bookmarks.scopeHint": "이 북마크가 아티팩트 사이드바에 표시되는 범위입니다.",
		"artifacts.bookmarks.scopeProject": "프로젝트에 북마크",
		"artifacts.bookmarks.scopeWorkspace": "워크스페이스에 북마크",
		"artifacts.bookmarks.showAll": "모두 표시 (범위 무시)",
		"artifacts.bookmarks.title": "북마크한 아티팩트",
		"artifacts.broker.allowConnectionQuestion": "이 연결을 허용하시겠습니까?",
		"artifacts.broker.allowLinkForeverHint": "“예, 항상 허용”은 모든 기기에서 이 호스트로의 링크를 허용된 상태로 유지합니다(서버에 저장됨). 네트워크 요청은 허용하지 않습니다.",
		"artifacts.broker.allowLinkQuestion": "이 호스트로의 링크를 허용하시겠습니까?",
		"artifacts.broker.allowLinkSessionHint": "“이 세션만”은 탭을 다시 로드하거나 닫을 때까지 이 아티팩트가 이 호스트로의 링크를 열 수 있게 합니다.",
		"artifacts.broker.allowForever": "예, 항상 허용",
		"artifacts.broker.allowForeverHint": "“예, 항상 허용”은 모든 기기에서 이 호스트를 허용된 상태로 유지합니다(서버에 저장됨).",
		"artifacts.broker.allowSession": "예, 이 세션만",
		"artifacts.broker.allowSessionHint": "“이 세션만”은 탭을 다시 로드하거나 닫을 때까지 이 호스트를 허용된 상태로 유지합니다.",
		"artifacts.broker.allowStoreQuestion": "이 페이지가 데이터를 저장하도록 허용하시겠습니까?",
		"artifacts.broker.allowTab": "예, 이 탭에 허용",
		"artifacts.broker.allowTabHint": "탭을 다시 로드하거나 닫을 때까지 허용된 상태로 유지됩니다.",
		"artifacts.broker.bookmarkHint": "이 아티팩트를 북마크하면 “예, 항상 허용” 옵션도 사용할 수 있습니다.",
		"artifacts.broker.connectHost": "이 아티팩트가 연결하려는 대상:",
		"artifacts.broker.deny": "아니요, 거부",
		"artifacts.broker.kind.lan": "이 서버의 로컬 네트워크",
		"artifacts.broker.kind.loopback": "이 서버가 실행 중인 컴퓨터(localhost)",
		"artifacts.broker.kind.public": "공개 사이트",
		"artifacts.broker.linkTitle": "링크 열기",
		"artifacts.broker.networkTitle": "네트워크 요청",
		"artifacts.broker.openLinkHint": "새 브라우저 탭에서 열립니다.",
		"artifacts.broker.openLinkHost": "이 아티팩트가 링크를 열려는 대상:",
		"artifacts.broker.resolvesTo": "→ {ip} ({kind})(으)로 확인됨",
		"artifacts.broker.storeLocation": "이 페이지가 데이터를 저장하려는 위치:",
		"artifacts.broker.storeLocationHint": "파일은 TwiCC가 실행되는 컴퓨터의 페이지 옆에 기록됩니다.",
		"artifacts.broker.storeTitle": "데이터 저장",
		"artifacts.broker.warning.lan.address": "TwiCC가 실행되는 컴퓨터의 로컬 네트워크 주소입니다. 브라우저가 아니라 TwiCC 서버가 이곳에서 요청합니다.",
		"artifacts.broker.warning.lan.domain": "{hostname}이(가) TwiCC가 실행되는 컴퓨터의 로컬 네트워크 주소로 확인됩니다. 브라우저가 아니라 TwiCC 서버가 이곳에서 요청합니다.",
		"artifacts.broker.warning.loopback.address": "TwiCC가 실행되는 컴퓨터(localhost)입니다. 브라우저가 아니라 TwiCC 서버가 이곳에서 요청합니다.",
		"artifacts.broker.warning.loopback.domain": "{hostname}이(가) TwiCC가 실행되는 컴퓨터(localhost)로 확인됩니다. 브라우저가 아니라 TwiCC 서버가 이곳에서 요청합니다.",
		"artifacts.broker.widgetSource": "“{bookmark}”의 위젯 “{widget}”의 요청:",
		"artifacts.browser.backToBookmarks": "북마크로 돌아가기",
		"artifacts.browser.bookmarkMissing": "이 북마크는 더 이상 존재하지 않습니다.",
		"artifacts.browser.editBookmark": "아티팩트 북마크 편집",
		"artifacts.browser.fileMissing": "{file} 파일이 이동되었거나 이름이 변경되었거나 삭제되었습니다.",
		"artifacts.browser.loading": "불러오는 중…",
		"artifacts.browser.openInSession": "세션에서 열기",
		"artifacts.browser.openSourceSession": "이 아티팩트를 만든 세션 열기",
		"artifacts.browser.pendingHosts": "결정을 기다리는 네트워크 호스트 {count}개",
		"artifacts.browser.remove": "제거",
		"artifacts.browser.removeBookmark": "북마크 제거",
		"artifacts.browser.select": "아티팩트 선택",
		"artifacts.browser.share": "아티팩트 공유",
		"artifacts.browser.shareLinks": "아티팩트 공유 (활성 링크 {count}개)",
		"artifacts.browser.shareUpdates": "아티팩트 공유 — 보낼 업데이트 {count}개",
		"artifacts.browser.unavailable": "이 아티팩트는 더 이상 사용할 수 없습니다.",
		"artifacts.help.whatAreArtifacts": "아티팩트란 무엇입니까?",
		"artifacts.inline.goToLatest": "최신 버전으로 이동",
		"artifacts.inline.invalid": "인라인 아티팩트가 올바르지 않습니다: {error}",
		"artifacts.inline.loading": "인라인 아티팩트 불러오는 중",
		"artifacts.inline.notIncluded": "인라인 아티팩트가 포함되지 않음",
		"artifacts.inline.openInTab": "아티팩트 탭에서 열기",
		"artifacts.inline.replaced": "이 아티팩트는 대체되었습니다. 최신 버전은 대화의 뒷부분에 표시됩니다.",
		"artifacts.inline.unavailable": "인라인 아티팩트를 사용할 수 없음",
		"artifacts.network.allow": "허용",
		"artifacts.network.allowAnyway": "그래도 허용",
		"artifacts.network.allowSelected": "선택 항목 허용 ({count})",
		"artifacts.network.deny": "거부",
		"artifacts.network.empty": "이 아티팩트에 네트워크 활동이 없습니다.",
		"artifacts.network.errors.request": "요청 실패 ({status})",
		"artifacts.network.hostsHint": "이 아티팩트가 접근할 수 있는 호스트입니다. 미리보기에서는 사용자 본인에게, 모든 공유에서는 방문자에게 적용됩니다. 거부된 요청은 누가 트리거했는지와 함께 표시됩니다.",
		"artifacts.network.kind.lan": "로컬 네트워크",
		"artifacts.network.kind.loopback": "루프백",
		"artifacts.network.kind.public": "공개",
		"artifacts.network.loading": "불러오는 중…",
		"artifacts.network.ownerPreview": "미리보기에서의 본인",
		"artifacts.network.refusedCount": "{count}개 거부됨",
		"artifacts.network.resolvesTo": "{host} ({kind})이(가) {target}(으)로 확인됩니다",
		"artifacts.network.sharedHostWarning": "TwiCC 서버가 방문자의 브라우저가 아니라 이곳에서 요청하며, 이 아티팩트를 공유한 모든 곳의 익명 방문자가 이 호스트에 접근할 수 있습니다.",
		"artifacts.network.state.allowed": "허용됨",
		"artifacts.network.state.denied": "거부됨",
		"artifacts.network.state.pending": "대기 중",
		"artifacts.network.targetLan": "TwiCC가 실행되는 컴퓨터의 로컬 네트워크 주소",
		"artifacts.network.targetLoopback": "TwiCC가 실행되는 컴퓨터(localhost)",
		"artifacts.network.title": "네트워크 접근",
		"artifacts.network.undoDeny": "거부 취소",
		"artifacts.links.empty": "이 아티팩트에 대한 링크 결정이 없습니다.",
		"artifacts.links.hint": "이 아티팩트가 새 탭에서 열 수 있는 호스트입니다. 사용자 본인과 모든 공유의 방문자에게 적용됩니다. 링크를 허용해도 네트워크 접근은 허용되지 않습니다.",
		"artifacts.links.state.allowed": "허용됨",
		"artifacts.links.state.denied": "거부됨",
		"artifacts.links.state.session": "이 탭",
		"artifacts.links.state.sessionDenied": "이 탭에서 거부됨",
		"artifacts.links.title": "링크",
		"artifacts.sharing.bookmarkFirst": "아티팩트 공유 (먼저 북마크함)",
		"artifacts.sharing.configure": "설정 → 공유에서 공유 호스트를 구성하십시오.",
		"artifacts.sharing.configureLinks": "링크를 만들려면 설정 → 공유에서 공유 호스트를 구성하십시오.",
		"artifacts.sharing.share": "아티팩트 공유",
		"artifacts.sharing.shareMenu": "공유…",
		"artifacts.sharing.thisArtifact": "이 아티팩트 공유",
		"artifacts.shell.blockedHosts": "이 아티팩트가 {hosts}에 접근하려 했지만 공유 소유자가 이 호스트를 허용하지 않아 페이지 일부가 동작하지 않을 수 있습니다.",
		"artifacts.shell.blockedLinkHosts": "이 아티팩트가 {hosts}로의 링크를 열려고 했지만 공유 소유자가 이 호스트로의 링크를 허용하지 않았습니다.",
		"artifacts.shell.dismiss": "닫기",
		"artifacts.shell.frameTitle": "아티팩트",
		"artifacts.shell.reload": "다시 로드",
		"artifacts.shell.updated": "이 아티팩트가 업데이트되었습니다 — {reload}",
		"artifacts.widgets.frameTitle": "위젯: {name}",
		"artifacts.widgets.missing": "이 위젯의 파일이 없습니다. 이동, 이름 변경 또는 삭제되었습니다.",
		"artifacts.widgets.open": "아티팩트 열기",
		"artifacts.widgets.reload": "위젯 다시 로드",
		"artifacts.widgets.add": "추가",
		"artifacts.widgets.added": "추가됨",
		"artifacts.widgets.addRefused": "이 위젯은 추가할 수 없습니다.",
		"artifacts.widgets.addTitle": "위젯 추가",
		"artifacts.widgets.loadError": "위젯을 불러올 수 없습니다.",
		"artifacts.widgets.none": "북마크한 아티팩트에서 위젯을 찾을 수 없습니다.",
		"artifacts.widgets.noneHelp": "위젯 만드는 방법",
		"artifacts.widgets.retry": "다시 시도",
		"artifacts.widgets.addButton": "위젯 추가",
		"artifacts.widgets.boardFull": "위젯 보드가 가득 찼습니다. 위젯은 최대 {count}개까지 담을 수 있습니다.",
		"artifacts.widgets.boardTitle": "위젯 보드 편집 중",
		"artifacts.widgets.editBoard": "위젯 편집",
		"artifacts.widgets.whatAreWidgets": "위젯이란?",
		"auth.errors.invalidPassword": "비밀번호가 올바르지 않습니다.",
		"auth.errors.network": "네트워크 오류",
		"auth.errors.noPassword": "비밀번호가 설정되지 않았습니다.",
		"auth.login.errors.invalidPassword": "비밀번호가 올바르지 않습니다.",
		"auth.login.errors.network": "네트워크 오류",
		"auth.login.passwordLabel": "비밀번호",
		"auth.login.passwordPlaceholder": "비밀번호 입력",
		"auth.login.passwordRequired": "계속하려면 비밀번호가 필요합니다.",
		"auth.login.signIn": "로그인",
		"auth.logout": "로그아웃",
		"backend.claude.waiting_workflows": "{count}개 워크플로 대기 중",
		"browser.address.placeholder": "URL 입력 — 예: localhost:5173",
		"browser.capture.errors.browserCleared": "브라우저를 비웠습니다",
		"browser.capture.errors.inProgress": "이미 캡처가 진행 중입니다",
		"browser.capture.errors.modeChanged": "선택 모드가 변경되었습니다",
		"browser.capture.errors.noImage": "이미지를 받지 못했습니다",
		"browser.capture.errors.notConnected": "컴패니언이 연결되지 않았습니다",
		"browser.capture.errors.pageNavigating": "페이지 이동으로 캡처가 중단되었습니다",
		"browser.capture.errors.pageReloaded": "페이지를 다시 로드했습니다",
		"browser.capture.errors.paneClosed": "브라우저 페인이 닫혔습니다",
		"browser.capture.errors.selectionChanged": "선택이 변경되었습니다",
		"browser.capture.errors.timedOut": "캡처 시간이 초과되었습니다",
		"browser.clipboard.copyFailed": "클립보드에 복사하지 못했습니다",
		"browser.commands.openSavedUrl": "저장한 URL 열기…",
		"browser.commands.saveCurrentUrl": "현재 URL 저장…",
		"browser.companion.status.absent": "이 페이지에 컴패니언 스크립트가 없습니다 — 실제 기록, 요소 선택, 오류 캡처를 사용할 수 없습니다. 추가 방법을 보려면 클릭하세요.",
		"browser.companion.status.checking": "TwiCC 컴패니언 스크립트를 확인하는 중…",
		"browser.companion.status.connected": "컴패니언 연결됨 — 실제 탐색 기록, 요소 선택, 페이지 오류 캡처를 사용할 수 있습니다. 이 탭의 도움말을 보려면 클릭하세요.",
		"browser.display.exitFullscreen": "전체 화면 종료",
		"browser.display.exitResponsive": "반응형 모드 종료",
		"browser.display.fullscreen": "전체 화면",
		"browser.display.responsive": "반응형 모드 — 기기 크기로 미리보기",
		"browser.empty.enterUrl": "위에 URL을 입력하면 프로젝트를 미리 볼 수 있습니다 — 예: 개발 서버.",
		"browser.empty.saveHint": "페이지를 불러오면 도구 모음에서 이 프로젝트나 워크스페이스에 해당 URL을 저장할 수 있습니다.",
		"browser.empty.setupHint": "개발 서버를 이곳에 표시하려면 개발용 설정 몇 가지(프레이밍 허용, 쿠키, 컴패니언 스크립트)가 필요한 경우가 많습니다. 먼저 {guide}를 읽어 보거나, 에이전트에게 설정을 맡기세요:",
		"browser.errors.embeddingRefused": "이 사이트는 임베드를 거부합니다({reason}) — 아래 프레임은 비어 있을 가능성이 큽니다. 대신 \"새 브라우저 탭에서 열기\"를 사용하거나, 개발 환경에서 프레이밍을 허용하는 방법은 {guide}를 참고하거나, 에이전트에게 설정을 맡기세요:",
		"browser.errors.mixedContent": "TwiCC는 https로 제공되므로 브라우저가 이 http:// URL의 임베드를 차단합니다(혼합 콘텐츠). 대신 새 탭에서 열거나 https로 제공하세요 — {guide}를 참고하세요.",
		"browser.errors.pageCount": "이 페이지에 오류 {count}개 — 클릭하면 메시지에 추가됩니다",
		"browser.errors.serverUnreachable": "서버가 응답하지 않았습니다({reason}) — 실행 중인가요?",
		"browser.frame.title": "브라우저",
		"browser.help.addInstructions": "메시지에 지침 추가",
		"browser.help.companionHint": "이 페이지에는 TwiCC 컴패니언 스크립트가 없습니다. 개발 페이지에 추가하면 실제 탐색 기록, 요소 선택(페이지의 일부를 클릭해 에이전트에게 설명), 페이지 오류 캡처를 사용할 수 있습니다({guide} 참고):",
		"browser.help.copied": "복사했습니다!",
		"browser.help.copyInstructions": "에이전트용 지침 복사",
		"browser.help.copySnippet": "스니펫 복사",
		"browser.help.dismiss": "닫기",
		"browser.help.guide": "브라우저 탭 가이드",
		"browser.message.added": "메시지에 추가했습니다",
		"browser.navigation.back": "뒤로",
		"browser.navigation.chooseHomeUrl": "홈 — 저장한 URL 선택",
		"browser.navigation.clear": "브라우저 비우기(페이지를 내려 리소스 확보)",
		"browser.navigation.forward": "앞으로",
		"browser.navigation.homeUrl": "홈 — {url}",
		"browser.navigation.noHomeUrl": "홈(이 프로젝트에 저장된 URL 없음)",
		"browser.navigation.openExternal": "새 브라우저 탭에서 열기",
		"browser.navigation.refresh": "새로 고침",
		"browser.savedUrls.add": "URL 추가",
		"browser.savedUrls.editSaved": "URL 저장됨 — 편집…",
		"browser.savedUrls.errors.duplicate": "중복된 브라우저 URL: {url}",
		"browser.savedUrls.errors.invalid": "브라우저 URL은 유효한 http(s) URL이어야 합니다: \"{url}\"",
		"browser.savedUrls.errors.remove": "URL을 제거하지 못했습니다",
		"browser.savedUrls.errors.save": "URL을 저장하지 못했습니다",
		"browser.savedUrls.errors.saveStatus": "저장하지 못했습니다({status})",
		"browser.savedUrls.errors.setDefault": "기본 URL을 설정하지 못했습니다",
		"browser.savedUrls.homeDefault": "홈 기본값",
		"browser.savedUrls.label": "레이블(선택)",
		"browser.savedUrls.labelPlaceholder": "예: Storybook, Front dev…",
		"browser.savedUrls.levelDefault": "이 단계의 홈 기본값",
		"browser.savedUrls.makeDefault": "홈 기본값으로 지정",
		"browser.savedUrls.open": "저장한 URL 열기…",
		"browser.savedUrls.remove": "제거",
		"browser.savedUrls.removeSaved": "저장한 이 URL 제거",
		"browser.savedUrls.saved": "저장됨",
		"browser.savedUrls.saveFor": "저장 대상…",
		"browser.savedUrls.saveMenu": "이 URL 저장…",
		"browser.savedUrls.saveTitle": "이 URL 저장",
		"browser.savedUrls.urlPlaceholder": "예: http://localhost:3000",
		"browser.selection.start": "요소 선택",
		"browser.selection.stop": "요소 선택 중지",
		"changelog.category.added": "추가됨",
		"changelog.category.changed": "변경됨",
		"changelog.category.deprecated": "지원 중단",
		"changelog.category.fixed": "수정됨",
		"changelog.category.removed": "제거됨",
		"changelog.category.security": "보안",
		"changelog.category.summary": "요약",
		"changelog.counter": "{current} / {total}",
		"changelog.empty": "변경 기록이 없습니다.",
		"changelog.image": "이미지",
		"changelog.loadError": "변경 기록을 불러오지 못했습니다: {error}",
		"changelog.loading": "변경 기록을 불러오는 중…",
		"changelog.namedTitle": "새로운 기능 ({version})",
		"changelog.next": "다음",
		"changelog.previous": "이전",
		"changelog.sinceTitle": "v{previous} 이후 새로운 기능: v{version}",
		"changelog.sponsor.action": "GitHub에서 후원",
		"changelog.sponsor.description": "TwiCC는 1인 개발자가 만든 무료 도구입니다. Claude Code와 Codex 작업이 더 편해졌다면 개발을 후원해 주세요.",
		"changelog.sponsor.thanks": "작은 후원도 큰 힘이 됩니다 — 감사합니다!",
		"changelog.sponsorTitle": "TwiCC가 마음에 드시나요?",
		"changelog.title": "새로운 기능",
		"changelog.versionTitle": "v{version}의 새로운 기능",
		"code.comments.add": "코드 댓글 추가",
		"code.comments.addAll": "모두 추가 ({count})",
		"code.comments.addToMessage": "메시지에 추가",
		"code.comments.dismissHelp": "다시 표시하지 않기",
		"code.comments.help": "다음 메시지에 넣을 코드 줄에 주석을 달 수 있습니다. \"메시지에 추가\"를 사용하면 서식이 적용된 댓글이 메시지 입력창에 삽입됩니다. 여러 파일의 여러 줄에 주석을 달아 한꺼번에 보낼 수 있습니다.",
		"code.comments.placeholder": "댓글 추가...",
		"commands.back": "이전 단계로",
		"commands.commandPlaceholder": "명령 입력...",
		"commands.context.archiveSession": "세션 보관",
		"commands.context.collapseMessageInput": "메시지 입력창 접기",
		"commands.context.deleteDraft": "초안 삭제",
		"commands.context.expandMessageInput": "메시지 입력창 펼치기",
		"commands.context.firstMessage": "첫 메시지로 이동",
		"commands.context.focusMessageInput": "메시지 입력창 포커스",
		"commands.context.focusPendingRequest": "대기 중인 요청 포커스",
		"commands.context.focusProjectSelector": "프로젝트 선택기 포커스",
		"commands.context.focusSessionFilter": "세션 필터 포커스",
		"commands.context.forceKillProcess": "프로세스 강제 종료",
		"commands.context.lastMessage": "마지막 메시지로 이동",
		"commands.context.loadLayout": "레이아웃 불러오기…",
		"commands.context.markRead": "읽음으로 표시",
		"commands.context.markUnread": "읽지 않음으로 표시",
		"commands.context.maximizePane": "포커스된 페인 최대화",
		"commands.context.minimizePane": "포커스된 페인 최소화",
		"commands.context.moveTab": "현재 탭 이동…",
		"commands.context.muteSession": "알림 및 읽지 않음 표시 음소거",
		"commands.context.nextMessageBlock": "다음 메시지 블록",
		"commands.context.pinMode": "고정 모드 변경…",
		"commands.context.previousMessageBlock": "이전 메시지 블록",
		"commands.context.renameSession": "세션 이름 변경",
		"commands.context.restorePane": "최대화된 페인 복원",
		"commands.context.saveLayout": "레이아웃 저장…",
		"commands.context.sessionChrome": "세션 Claude in Chrome MCP 변경…",
		"commands.context.sessionContext": "세션 컨텍스트 크기 변경…",
		"commands.context.sessionEffort": "세션 추론 강도 변경…",
		"commands.context.sessionFastMode": "세션 빠른 모드 변경…",
		"commands.context.sessionModel": "세션 모델 변경…",
		"commands.context.sessionPermission": "세션 권한 모드 변경…",
		"commands.context.sessionThinking": "세션 사고 설정 변경…",
		"commands.context.stopProcess": "프로세스 정지",
		"commands.context.toggleSidebar": "사이드바 켜기/끄기",
		"commands.context.unarchiveSession": "세션 보관 해제",
		"commands.filterPlaceholder": "필터...",
		"commands.more": "외 {count}개",
		"commands.noMatches": "일치하는 명령이 없습니다",
		"commands.targetIdentity": "{target}",
		"commands.untrustedProject": "신뢰하지 않는 프로젝트",
		"commands.untrustedProjectTooltip": "이 프로젝트는 신뢰하지 않습니다",
		"common.actions.add": "추가",
		"common.actions.apply": "적용",
		"common.actions.archive": "보관",
		"common.actions.cancel": "취소",
		"common.actions.close": "닫기",
		"common.actions.continue": "계속",
		"common.actions.create": "만들기",
		"common.actions.delete": "삭제",
		"common.actions.edit": "편집",
		"common.actions.expand": "펼치기",
		"common.actions.manage": "관리",
		"common.actions.ok": "확인",
		"common.actions.reload": "다시 로드",
		"common.actions.rename": "이름 변경",
		"common.actions.resetToDefault": "기본값으로 초기화",
		"common.actions.retry": "다시 시도",
		"common.actions.save": "저장",
		"common.actions.search": "검색",
		"common.actions.share": "공유",
		"common.actions.unarchive": "보관 해제",
		"common.actions.viewHelp": "도움말 보기",
		"common.android.errors.actionFailed": "이 작업을 완료하지 못했습니다. 페이지를 다시 로드한 뒤 다시 시도하세요.",
		"common.android.errors.closed": "Android 앱과의 연결이 끊어졌습니다. 페이지를 다시 로드한 뒤 다시 시도하세요.",
		"common.android.errors.invalidNotification": "알림 대상이 올바르지 않습니다.",
		"common.android.errors.speechPreparing": "음성 읽기를 준비하는 중입니다. 잠시 후 다시 시도하세요.",
		"common.android.errors.tooLarge": "이 작업의 데이터가 너무 많습니다. 선택 범위를 줄여 보세요.",
		"common.android.errors.unreachable": "Android 앱에 연결하지 못했습니다. 페이지를 다시 로드한 뒤 다시 시도하세요.",
		"common.codeComments.unsentCount": "아직 보내지 않은 코드 댓글 {count}개",
		"common.dates.presets.10days": "10일",
		"common.dates.presets.20days": "20일",
		"common.dates.presets.24hours": "24시간",
		"common.dates.presets.2months": "2개월",
		"common.dates.presets.30days": "30일",
		"common.dates.presets.3days": "3일",
		"common.dates.presets.3months": "3개월",
		"common.dates.presets.6months": "6개월",
		"common.dates.presets.7days": "7일",
		"common.dates.presets.last24Hours": "최근 24시간",
		"common.dates.presets.olderThan": "{duration} 이전",
		"common.display.sideBySideNarrowHint": "화면이 너무 좁으면 비활성화됩니다.",
		"common.display.wordWrap": "자동 줄 바꿈",
		"common.entities.project": "프로젝트",
		"common.entities.projects": "프로젝트",
		"common.entities.sessions": "세션",
		"common.entities.workspace": "워크스페이스",
		"common.entities.workspaces": "워크스페이스",
		"common.errors.loadData": "데이터를 불러오는 중 오류가 발생했습니다",
		"common.errors.unknown": "알 수 없는 오류",
		"common.fields.browserUrls": "브라우저 URL",
		"common.fields.color": "색상",
		"common.fields.name": "이름",
		"common.fields.optional": "(선택)",
		"common.filters.showArchived": "보관된 항목 표시",
		"common.git.badge.both": "스테이지됨: {staged} · 스테이지 안 됨: {unstaged}",
		"common.git.badge.staged": "스테이지됨: {status}",
		"common.git.badge.unstaged": "스테이지 안 됨: {status}",
		"common.git.conflict.AA": "충돌 — 양쪽에서 추가",
		"common.git.conflict.AU": "충돌 — 우리 쪽에서 추가",
		"common.git.conflict.DD": "충돌 — 양쪽에서 삭제",
		"common.git.conflict.DU": "충돌 — 우리 쪽에서 삭제",
		"common.git.conflict.UA": "충돌 — 상대 쪽에서 추가",
		"common.git.conflict.UD": "충돌 — 상대 쪽에서 삭제",
		"common.git.conflict.unmerged": "충돌 — 병합되지 않음",
		"common.git.conflict.UU": "충돌 — 양쪽에서 수정",
		"common.git.status.added": "추가됨",
		"common.git.status.copied": "복사됨",
		"common.git.status.deleted": "삭제됨",
		"common.git.status.modified": "수정됨",
		"common.git.status.renamed": "이름 변경됨",
		"common.git.status.untracked": "추적되지 않음",
		"common.groups.add": "그룹 추가",
		"common.groups.addItem": "{item} 추가",
		"common.groups.cancelNew": "새 그룹 취소",
		"common.groups.cancelRename": "그룹 이름 변경 취소",
		"common.groups.collapseCount": "{group} 접기 ({count})",
		"common.groups.deleteKeepItems": "그룹을 삭제하고 항목은 그룹 밖에 유지",
		"common.groups.dropItem": "여기에 {item} 놓기",
		"common.groups.empty": "이 그룹에 항목이 없습니다",
		"common.groups.expandCount": "{group} 펼치기 ({count})",
		"common.groups.items.combo.add": "조합 추가",
		"common.groups.items.combo.addToGroup": "{group}에 조합 추가",
		"common.groups.items.combo.delete": "조합 삭제",
		"common.groups.items.combo.drop": "조합을 이 그룹으로 끌어오세요",
		"common.groups.items.combo.duplicate": "조합 복제",
		"common.groups.items.combo.edit": "조합 편집",
		"common.groups.items.custom.add": "{item} 추가",
		"common.groups.items.custom.addToGroup": "{group}에 {item} 추가",
		"common.groups.items.custom.delete": "{item} 삭제",
		"common.groups.items.custom.drop": "이 그룹으로 {item} 끌어오기",
		"common.groups.items.custom.duplicate": "{item} 복제",
		"common.groups.items.custom.edit": "{item} 편집",
		"common.groups.items.snippet.add": "스니펫 추가",
		"common.groups.items.snippet.addToGroup": "{group}에 스니펫 추가",
		"common.groups.items.snippet.delete": "스니펫 삭제",
		"common.groups.items.snippet.drop": "이 그룹으로 스니펫 끌어오기",
		"common.groups.items.snippet.duplicate": "스니펫 복제",
		"common.groups.items.snippet.edit": "스니펫 편집",
		"common.groups.name": "그룹 이름",
		"common.groups.newName": "새 그룹 이름",
		"common.groups.rename": "그룹 이름 변경",
		"common.groups.saveName": "그룹 이름 저장",
		"common.labels.model": "모델",
		"common.labels.unknown": "알 수 없음",
		"common.layouts.defaultForNewSessions": "새 세션의 기본 레이아웃",
		"common.options.inherit": "상속",
		"common.providerStatus.outage.degraded_performance": "{vendor} 측에서 {product}의 성능이 저하되고 있습니다",
		"common.providerStatus.outage.major_outage": "{vendor} 측에서 {product}에 대규모 장애가 발생하고 있습니다",
		"common.providerStatus.outage.partial_outage": "{vendor} 측에서 {product}에 부분 장애가 발생하고 있습니다",
		"common.providerStatus.outage.under_maintenance": "{vendor} 측에서 {product}를 점검 중입니다",
		"common.providerStatus.phrase.degraded_performance": "현재 성능이 저하되고 있습니다",
		"common.providerStatus.phrase.major_outage": "현재 대규모 장애가 발생하고 있습니다",
		"common.providerStatus.phrase.partial_outage": "현재 부분 장애가 발생하고 있습니다",
		"common.providerStatus.phrase.under_maintenance": "현재 점검 중입니다",
		"common.providerStatus.resolved": "{vendor} 측의 {product} 문제가 해결되었습니다 ({window})",
		"common.providerStatus.title": "{vendor} 상태 업데이트",
		"common.reorder.drag": "끌어서 순서 변경",
		"common.reorder.instructions": "{count}개 중 {position}번째 항목입니다. 끌거나 위, 아래 방향키, Home, End 키를 사용하세요.",
		"common.reorder.moved": "{count}개 중 {position}번째로 이동했습니다.",
		"common.select.filter": "필터",
		"common.select.filterLabel": "{label} 필터",
		"common.select.filterPlaceholder": "필터...",
		"common.select.noMatch": "일치하는 항목 없음",
		"common.sessionCount": "세션 {count}개",
		"common.status.archived": "보관됨",
		"common.status.enabled": "사용",
		"common.status.loading": "불러오는 중...",
		"common.status.off": "끔",
		"common.time.justNow": "방금",
		"composer.actions.applySettings": "설정 적용",
		"composer.actions.clear": "지우기",
		"composer.actions.clearAttachments": "첨부 파일 지우기",
		"composer.actions.clearMenu": "지우기 옵션 더 보기",
		"composer.actions.clearText": "텍스트 지우기",
		"composer.actions.collapse": "메시지 입력창 접기",
		"composer.actions.keepDraft": "초안으로 유지",
		"composer.actions.reset": "초기화",
		"composer.actions.resetSettings": "설정 초기화",
		"composer.actions.send": "보내기",
		"composer.attachments.add": "파일 첨부",
		"composer.attachments.attention": "확인이 필요한 항목 {count}개",
		"composer.attachments.count": "파일 {count}개 첨부됨",
		"composer.attachments.errors.resizeLoad": "크기 조정용 이미지를 불러오지 못했습니다",
		"composer.attachments.filesAttached": "파일 {count}개 첨부됨",
		"composer.attachments.legacyAttention": "이전 첨부 파일 {count}개를 변환하지 못했습니다 — 제거하세요",
		"composer.attachments.legacyFailed": "변환하지 못했습니다. 제거하세요",
		"composer.attachments.legacyPreparing": "이전 첨부 파일 준비 중",
		"composer.attachments.missing": "파일을 더 이상 사용할 수 없음",
		"composer.attachments.preparing": "준비 중",
		"composer.attachments.removeAll": "모두 제거",
		"composer.attachments.screenshotWait": "스크린샷을 업로드하는 중입니다. 업로드가 끝나면 메시지가 전송됩니다.",
		"composer.attachments.uploadFailed": "업로드 실패",
		"composer.attachments.uploading": "업로드 중",
		"composer.attachments.uploadingBadge": "업로드 중",
		"composer.attachments.uploadInterrupted": "업로드가 중단되었습니다. 파일을 다시 첨부하세요",
		"composer.attachments.uploadPaused": "업로드 일시 중지",
		"composer.attachments.waitingConnection": "연결 대기 중",
		"composer.commands.claude_code.compact": "대화 기록을 지우되 요약은 컨텍스트에 유지",
		"composer.commands.claude_code.compactHint": "[요약 지침]",
		"composer.commands.claude_code.context": "현재 컨텍스트 창 사용량을 표시합니다",
		"composer.commands.claude_code.cost": "현재 세션의 비용을 표시합니다",
		"composer.commands.claude_code.goal": "평가자 에이전트가 충족을 확인할 때까지 Claude가 턴을 넘어 계속 작업하는 완료 조건을 설정합니다. 인수 없이 실행하면 상태를 표시하고, 'clear'로 취소합니다",
		"composer.commands.claude_code.goalHint": "[조건 {'|'} clear]",
		"composer.commands.claude_code.init": "코드베이스 문서가 포함된 새 CLAUDE.md 파일을 초기화합니다",
		"composer.commands.claude_code.loop": "세션이 끝날 때까지 지정한 간격마다 프롬프트나 슬래시 명령을 반복 실행합니다(예: /loop 5m /foo, 기본값 10m)",
		"composer.commands.claude_code.loopHint": "[간격] [명령 또는 프롬프트]",
		"composer.commands.claude_code.research": "여러 웹 출처를 통해 질문을 조사하고, 주장을 교차 검증한 뒤 인용이 포함된 보고서를 반환합니다",
		"composer.commands.claude_code.researchHint": "{'<'}질문{'>'}",
		"composer.commands.clearFirst": "명령을 사용하려면 먼저 메시지를 지워야 합니다",
		"composer.commands.codex.compact": "대화 컨텍스트를 요약으로 압축합니다",
		"composer.commands.codex.goal": "세션의 목표(Codex가 향해 작업하는 대상)를 설정하거나, 'clear'로 제거합니다",
		"composer.commands.codex.goalHint": "{'<'}목표{'>'} {'|'} clear",
		"composer.commands.codex.plan": "계획 모드로 전환합니다. Codex가 코드를 수정하기 전에 구현 계획을 설계합니다",
		"composer.commands.codex.planHint": "[프롬프트]",
		"composer.commands.empty": "사용 가능한 명령이 없습니다",
		"composer.commands.filter": "명령 필터...",
		"composer.commands.insertDollar": "$command 삽입",
		"composer.commands.insertSlash": "/command 삽입",
		"composer.commands.loading": "불러오는 중...",
		"composer.commands.noMatch": "일치하는 명령이 없습니다",
		"composer.commands.tags.builtin.global": "내장",
		"composer.commands.tags.builtin.project": "내장",
		"composer.commands.tags.builtinWorkflow.global": "내장 워크플로",
		"composer.commands.tags.builtinWorkflow.project": "내장 워크플로",
		"composer.commands.tags.plugin.global": "{plugin} 플러그인, 전역",
		"composer.commands.tags.plugin.project": "{plugin} 플러그인, 프로젝트",
		"composer.commands.tags.pluginWorkflow.global": "{plugin} 플러그인 워크플로, 전역",
		"composer.commands.tags.pluginWorkflow.project": "{plugin} 플러그인 워크플로, 프로젝트",
		"composer.commands.tags.scope.global": "전역",
		"composer.commands.tags.scope.project": "프로젝트",
		"composer.commands.tags.workflow.global": "워크플로, 전역",
		"composer.commands.tags.workflow.project": "워크플로, 프로젝트",
		"composer.comments.addToMessage": "메시지에 댓글 모두 추가 ({count}개)",
		"composer.comments.clearAll": "댓글 모두 지우기",
		"composer.comments.clearOne": "댓글 지우기",
		"composer.errors.addFile": "파일을 추가하지 못했습니다",
		"composer.errors.attachFileTitle": "파일을 첨부할 수 없습니다",
		"composer.errors.commandWithAnswers": "명령을 보내기 전에 일반 메시지를 사용하거나 질문 응답을 먼저 지워야 합니다.",
		"composer.errors.connectionUnavailable": "메시지를 보내지 못했습니다: 연결을 사용할 수 없습니다. 메시지는 입력창에 남아 있습니다.",
		"composer.errors.dismissQuestions": "질문을 닫지 못했습니다. 응답은 초안에 남아 있습니다.",
		"composer.errors.saveQuestionSend": "질문 전송을 저장하지 못했습니다. 메시지는 복구할 수 있도록 남아 있습니다.",
		"composer.errors.sendUnavailable": "지금은 보낼 수 없습니다. 메시지는 입력창에 있습니다. 전송이 가능해지면 보내십시오.",
		"composer.files.insertPath": "파일 경로 삽입",
		"composer.history.browse": "이전 메시지 찾아보기",
		"composer.history.empty": "이 세션에 메시지가 없습니다",
		"composer.history.filter": "메시지 필터...",
		"composer.history.loading": "불러오는 중...",
		"composer.history.noMatch": "일치하는 메시지가 없습니다",
		"composer.input.expandTooltip": "메시지 입력창 확장",
		"composer.input.label": "메시지 입력창",
		"composer.input.prepareLabel": "메시지 준비",
		"composer.lock.pendingRequest": "보내려면 대기 중인 요청에 응답해야 합니다",
		"composer.lock.preparing": "보내기 전에 세션 준비가 끝날 때까지 기다려야 합니다",
		"composer.questions.errors.deleted": "세션이 삭제되었습니다",
		"composer.questions.errors.disconnected": "WebSocket 연결이 끊겼습니다",
		"composer.questions.errors.load": "비동기 질문을 불러오지 못했습니다: {status}",
		"composer.questions.errors.notSent": "이 메시지는 전송되지 않았습니다. 수정하거나 다시 시도할 수 있습니다.",
		"composer.questions.errors.reconcile": "질문 전송을 조정하지 못했습니다: {status}",
		"composer.questions.errors.rejected": "서버가 이 메시지를 거부했습니다. 수정하거나 다시 시도할 수 있습니다.",
		"composer.questions.nextMessageMany": "다음 메시지와 함께 아래 질문들에 응답할 수 있습니다.",
		"composer.questions.nextMessageOne": "다음 메시지와 함께 아래 질문에 응답할 수 있습니다.",
		"composer.questions.recoveryNotice": "이 질문은 다른 곳에서 처리되었습니다. 응답은 초안에 보관됩니다.",
		"composer.shortcuts.commands": "{chars} = 명령",
		"composer.shortcuts.historyKeyboard": "! 및 Up/PageUp = 메시지 기록",
		"composer.shortcuts.historyTouch": "! = 메시지 기록",
		"composer.shortcuts.keyboard": "단축키: 어디서나: {'@'} = 파일 경로; {keys}로 전송",
		"composer.shortcuts.keyboardSendOnly": "단축키: {keys}로 전송",
		"composer.shortcuts.keyboardStartOnlyWithSend": "단축키: 시작 시: {startHints}; {keys}로 전송",
		"composer.shortcuts.keyboardWithStart": "단축키: 시작 시: {startHints}; 어디서나: {'@'} = 파일 경로; {keys}로 전송",
		"composer.shortcuts.sendWhileWorking": "지금 메시지를 보낼 수 있습니다. {provider}가 가능한 한 빨리(작업 중이거나 작업 후에) 받습니다.",
		"composer.shortcuts.touch": "단축키: 어디서나: {'@'} = 파일 경로",
		"composer.shortcuts.touchStartOnly": "단축키: 시작 시: {startHints}",
		"composer.shortcuts.touchWithStart": "단축키: 시작 시: {startHints}; 어디서나: {'@'} = 파일 경로",
		"composer.snippets.addGroup": "그룹 추가",
		"composer.snippets.addGroupTitle": "그룹 추가",
		"composer.snippets.addSnippet": "스니펫 추가",
		"composer.snippets.addTitle": "스니펫 추가",
		"composer.snippets.allProjects": "모든 프로젝트",
		"composer.snippets.editTitle": "스니펫 편집",
		"composer.snippets.empty": "아직 스니펫이 없습니다. 하나 추가하여 시작하십시오.",
		"composer.snippets.emptyBar": "스니펫 없음",
		"composer.snippets.errors.changed": "이 항목 또는 그룹이 변경되었습니다. 항목을 다시 연 뒤 다시 시도하십시오.",
		"composer.snippets.errors.groupMissing": "선택한 그룹이 더 이상 없습니다. 다른 그룹을 선택하십시오.",
		"composer.snippets.errors.groupNameRequired": "그룹 이름은 필수입니다.",
		"composer.snippets.errors.textRequired": "메시지 텍스트는 필수입니다.",
		"composer.snippets.group": "그룹",
		"composer.snippets.groupName": "그룹 이름",
		"composer.snippets.groupPlaceholder": "예: 리뷰",
		"composer.snippets.insertPlaceholder": "{placeholder} 삽입",
		"composer.snippets.label": "레이블",
		"composer.snippets.labelPlaceholder": "예: \"빠른 수정 요청\"",
		"composer.snippets.manage": "⚙ 관리",
		"composer.snippets.manageTitle": "메시지 스니펫 관리",
		"composer.snippets.message": "메시지",
		"composer.snippets.messagePlaceholder": "삽입할 메시지 텍스트...",
		"composer.snippets.noGroup": "없음",
		"composer.snippets.otherProjects": "다른 프로젝트",
		"composer.snippets.placeholders.date": "날짜",
		"composer.snippets.placeholders.datetime": "날짜/시간",
		"composer.snippets.placeholders.gitBranch": "Git 브랜치",
		"composer.snippets.placeholders.gitDir": "Git 디렉터리",
		"composer.snippets.placeholders.projectDir": "프로젝트 디렉터리",
		"composer.snippets.placeholders.projectName": "프로젝트 이름",
		"composer.snippets.placeholders.sessionDir": "세션 디렉터리",
		"composer.snippets.placeholders.sessionId": "세션 ID",
		"composer.snippets.placeholders.time": "시간",
		"composer.snippets.placeholdersHint": "삽입 시점에 값이 채워지는 플레이스홀더를 삽입할 수 있습니다:",
		"composer.snippets.placeholdersUnavailable": "일부 플레이스홀더를 사용할 수 없습니다",
		"composer.snippets.scope": "범위",
		"composer.snippets.unavailablePlaceholders": "사용할 수 없음: {placeholders}",
		"composer.snippets.warnings.duplicateLabel": "이 범위에 같은 레이블의 스니펫이 이미 있습니다. 그래도 저장하려면 다시 제출하십시오.",
		"composer.snippets.workspaceName": "워크스페이스 {name}",
		"composer.snippets.workspaceProjects": "{name} 프로젝트",
		"composer.status.answerToSend": "보내려면 대기 중인 요청에 응답해야 합니다",
		"composer.status.messageWaiting": "메시지가 대기 중입니다",
		"composer.status.messageWaitingWithFiles": "메시지 대기 중 · 파일 {count}개 첨부",
		"composer.status.questionsReadyWithMessage": "질문 {count}개 준비됨 · {message}",
		"composer.status.sendingPaused": "전송 일시 중지됨",
		"composer.status.startingProvider": "{provider} 프로세스를 시작하는 중...",
		"composer.storage.errors.readAborted": "초안 읽기가 중단되었습니다",
		"composer.storage.errors.transactionAborted": "초안 트랜잭션이 중단되었습니다",
		"composer.storage.errors.transactionFailed": "초안 트랜잭션이 실패했습니다",
		"composer.storage.upgradeBlocked": "초안 저장소 업그레이드가 차단되었습니다. 다른 TwiCC 탭을 닫은 뒤 이 페이지를 계속 열어 두십시오.",
		"composer.uploads.state.cancelling": "취소 중",
		"composer.uploads.state.finalizing": "마무리 중",
		"composer.uploads.state.interrupted": "중단됨",
		"composer.uploads.state.paused": "일시 중지됨",
		"composer.uploads.state.queued": "대기열",
		"diff.collapse.above.full": "위쪽 {count}줄 표시",
		"diff.collapse.above.short": "+{count}줄 위",
		"diff.collapse.above.title": "막대 위 {count}줄 표시",
		"diff.collapse.all.full": "변경 없는 {count}줄 모두 표시",
		"diff.collapse.all.short": "{count}개 모두 표시",
		"diff.collapse.all.unchanged": "+{count}줄 변경 없음",
		"diff.collapse.below.full": "아래쪽 {count}줄 표시",
		"diff.collapse.below.short": "+{count}줄 아래",
		"diff.collapse.below.title": "막대 아래 {count}줄 표시",
		"diff.collapse.count": "+{count}",
		"diff.collapse.preview": "+ 줄이 여기에 표시됩니다",
		"files.actions.copyFullPath": "전체 경로 복사",
		"files.actions.copyName": "이름 복사",
		"files.actions.copyPath": "경로 복사",
		"files.actions.copyRelativePath": "상대 경로 복사",
		"files.actions.download": "다운로드",
		"files.actions.downloadFile": "파일 다운로드",
		"files.actions.downloadFolderZip": "폴더 다운로드 (.zip)",
		"files.actions.move": "이동",
		"files.actions.newFile": "새 파일",
		"files.actions.newFolder": "새 폴더",
		"files.actions.refresh": "새로 고침",
		"files.actions.upload": "파일 업로드…",
		"files.actions.useAsProjectIcon": "프로젝트 아이콘으로 사용",
		"files.archive.empty": "이 아카이브는 비어 있습니다",
		"files.archive.fileCount": "파일 {count}개",
		"files.archive.folderCount": "폴더 {count}개",
		"files.archive.noMatch": "일치하는 항목 없음",
		"files.archive.search": "검색",
		"files.archive.showMore": "더 보기 ({count}개 남음)",
		"files.archive.sizes": "{size} (디스크상 {archiveSize})",
		"files.archive.truncatedSearch": "처음 {count}개 결과만 표시됩니다. 검색어를 좁혀 보십시오.",
		"files.clipboard.pathCopied": "경로를 클립보드에 복사했습니다",
		"files.clipboard.pathFailed": "경로를 복사하지 못했습니다",
		"files.commands.bookmarkArtifact": "이 아티팩트 북마크…",
		"files.commands.editBookmark": "아티팩트 북마크 편집…",
		"files.commands.shareArtifact": "이 아티팩트 공유…",
		"files.commands.toggleEdit": "파일 편집 모드 전환",
		"files.delete.confirm": "{name}을(를) 삭제하시겠습니까?",
		"files.delete.directoryWarning": "디렉터리와 모든 내용이 영구적으로 삭제됩니다.",
		"files.delete.title.directory": "디렉터리 삭제",
		"files.delete.title.file": "파일 삭제",
		"files.directories.browse": "디렉터리 찾아보기",
		"files.directories.hideHidden": "숨김 디렉터리 숨기기",
		"files.directories.none": "디렉터리 없음",
		"files.directories.parent": "상위 디렉터리로 이동",
		"files.directories.showHidden": "숨김 디렉터리 표시",
		"files.directories.toggleHidden": "숨김 디렉터리 전환",
		"files.editor.nextChange": "다음 변경",
		"files.editor.previousChange": "이전 변경",
		"files.editor.revert": "되돌리기",
		"files.editor.search": "편집기에서 검색",
		"files.editor.sideBySide": "나란히 보기",
		"files.editor.spacer": "간격",
		"files.editor.toggleEdit": "편집 모드 전환 (Alt+E)",
		"files.editor.viewInFiles": "파일 탭에서 보기",
		"files.editor.wrap": "줄바꿈",
		"files.errors.createHttp": "생성하지 못했습니다 (HTTP {status})",
		"files.errors.deleteHttp": "삭제하지 못했습니다 (HTTP {status})",
		"files.errors.load": "파일을 불러오지 못했습니다",
		"files.errors.loadDirectory": "디렉터리를 불러오지 못했습니다",
		"files.errors.loadNetwork": "네트워크 오류: 파일을 불러오지 못했습니다",
		"files.errors.loadTree": "디렉터리 트리를 불러오지 못했습니다",
		"files.errors.moveHttp": "이동하지 못했습니다 (HTTP {status})",
		"files.errors.nameEmpty": "이름은 비워 둘 수 없습니다",
		"files.errors.nameSlashes": "이름에 슬래시를 포함할 수 없습니다",
		"files.errors.network": "네트워크 오류",
		"files.errors.networkRetry": "네트워크 오류입니다. 다시 시도하십시오.",
		"files.errors.noSession": "첨부할 세션이 없습니다",
		"files.errors.renameHttp": "이름을 변경하지 못했습니다 (HTTP {status})",
		"files.errors.save": "파일을 저장하지 못했습니다",
		"files.errors.saveNetwork": "네트워크 오류: 파일을 저장하지 못했습니다",
		"files.errors.selectionOff": "선택 모드가 꺼져 있습니다",
		"files.move.destination": "대상: {path}",
		"files.move.source": "{name} 이동 중",
		"files.move.title.directory": "디렉터리 이동",
		"files.move.title.file": "파일 이동",
		"files.options.autoOpen": "자동 열기",
		"files.options.showHidden": "숨김 파일 표시",
		"files.options.showIgnored": "Git 무시 파일 표시",
		"files.options.title": "파일 옵션",
		"files.preview.binaryFile": "바이너리 파일({size})은 표시할 수 없습니다",
		"files.preview.emptyDocument": "이 문서에는 텍스트가 없습니다",
		"files.preview.htmlTitle": "HTML 미리보기",
		"files.preview.openNewTab": "새 탭에서 열기",
		"files.preview.pdf": "PDF 미리보기",
		"files.preview.reload": "미리보기 다시 로드",
		"files.preview.scrollTop": "맨 위로 스크롤",
		"files.preview.toggleHtml": "HTML 미리보기 전환",
		"files.preview.toggleMarkdown": "Markdown 미리보기 전환",
		"files.preview.toggleMermaid": "Mermaid 미리보기 전환",
		"files.preview.toggleTable": "표 미리보기 전환",
		"files.projectIcon.failed": "프로젝트 아이콘을 설정하지 못했습니다.",
		"files.projectIcon.success": "프로젝트 아이콘을 업데이트했습니다.",
		"files.projectIcon.tooLarge": "이미지가 너무 큽니다(최대 5MB).",
		"files.table.columnFilters": "열 필터",
		"files.table.columns": "열 ({visible}/{total})",
		"files.table.emptyCell": "비어 있음",
		"files.table.emptyFile": "이 파일은 비어 있습니다",
		"files.table.emptySheet": "이 시트는 비어 있습니다",
		"files.table.sheets": "시트",
		"files.table.filter": "필터",
		"files.table.filteredRowCount": "행: {total}개 중 {shown}개",
		"files.table.hideAll": "모두 숨기기",
		"files.table.invalidLine": "잘못된 JSON 줄",
		"files.table.invalidLines": "잘못된 JSON 줄 {count}개",
		"files.table.rawLine": "원본 줄",
		"files.table.missingCell": "없음",
		"files.table.nextRow": "다음",
		"files.table.noRows": "일치하는 행 없음",
		"files.table.previousRow": "이전",
		"files.table.rowCount": "행 {count}개",
		"files.table.rowTitle": "{line}번째 줄의 행",
		"files.table.search": "검색",
		"files.table.showAll": "모두 표시",
		"files.table.truncatedColumns": "열이 너무 많습니다. 처음 500개만 표시됩니다",
		"files.table.unnamedColumn": "열 {number}",
		"files.table.unterminatedQuote": "따옴표가 닫히지 않았습니다. 파일 끝까지 줄 단위로 읽습니다",
		"files.table.wrongColumnCount": "열 개수가 올바르지 않음",
		"files.table.wrongRows": "열 개수가 잘못된 행 {count}개",
		"files.lines.count": "줄 {count}개",
		"files.lines.filteredCount": "줄: {total}개 중 {shown}개",
		"files.lines.shapeArray": "배열 · {count}",
		"files.lines.shapeBoolean": "불리언",
		"files.lines.shapeInvalid": "잘못됨",
		"files.lines.shapeNull": "null",
		"files.lines.shapeNumber": "숫자",
		"files.lines.shapeObject": "객체 · {count}",
		"files.lines.shapeText": "문자열",
		"files.lines.title": "{line}번째 줄",
		"files.lines.withoutLabel": "기타",
		"files.preview.toggleTree": "트리 미리보기 전환",
		"files.preview.documentTooComplex": "문서가 너무 크거나 중첩이 너무 깊어 표시할 수 없습니다",
		"files.preview.invalidDocument": "파일을 구문 분석할 수 없습니다: {error}",
		"files.preview.invalidJson": "잘못된 JSON: {error}",
		"files.preview.toggleSvg": "SVG 미리보기 전환",
		"files.rename.newName": "새 이름",
		"files.rename.title.directory": "디렉터리 이름 변경",
		"files.rename.title.file": "파일 이름 변경",
		"files.roots.label": "루트:",
		"files.roots.missing": "디렉터리가 더 이상 없습니다",
		"files.route.bookmarkGone": "북마크한 아티팩트 {detail}을(를) 이 세션 범위에서 더 이상 사용할 수 없습니다.",
		"files.route.fileGone": "파일 {detail}을(를) 이 루트에서 더 이상 사용할 수 없습니다.",
		"files.route.invalidBookmark": "요청한 북마크 ID가 올바르지 않습니다.",
		"files.route.invalidPath": "요청한 파일 경로가 올바르지 않습니다.",
		"files.route.rootGone": "루트 {detail}을(를) 더 이상 사용할 수 없습니다.",
		"files.route.rootUnavailable": "루트 {detail}을(를) 사용할 수 없습니다.",
		"files.search.artifactsPlaceholder": "아티팩트 필터...",
		"files.search.noChanges": "변경 없음",
		"files.search.noMatches": "일치 항목 없음",
		"files.search.placeholder": "파일 필터...",
		"files.search.truncated": "일치 {count}개 — 처음 {shown}개 표시",
		"files.selection.artifact": "아티팩트 선택",
		"files.selection.file": "파일 선택",
		"files.selection.scrollToFile": "선택한 파일로 스크롤",
		"files.upload.cancelLabel": "{name} 업로드 취소",
		"files.upload.cancelledElsewhere": "다른 탭이나 다른 기기에서 업로드가 취소되었습니다.",
		"files.upload.cancelledTitle": "업로드 취소됨: {filename}",
		"files.upload.completedTitle": "{filename} 업로드 완료",
		"files.upload.connectionLost": "서버에 연결할 수 없습니다. 연결이 복구되면 업로드가 재개됩니다.",
		"files.upload.diskFull": "서버 디스크 공간이 부족합니다.",
		"files.upload.failedTitle": "업로드 실패: {filename}",
		"files.upload.fileMismatch": "선택한 파일이 이 업로드의 파일이 아닙니다.",
		"files.upload.fileUnreadable": "파일을 읽을 수 없습니다.",
		"files.upload.gone": "업로드가 더 이상 서버에 없습니다.",
		"files.upload.location.artifacts": "아티팩트 탭",
		"files.upload.location.composer": "메시지 입력창",
		"files.upload.location.files": "파일 탭",
		"files.upload.noAnswer": "서버가 응답하지 않았습니다.",
		"files.upload.noLongerExists": "업로드가 더 이상 서버에 존재하지 않습니다.",
		"files.upload.notFound": "서버에서 업로드를 찾을 수 없습니다.",
		"files.upload.pausedTitle": "업로드 일시 중지됨",
		"files.upload.pickedUnreadable": "선택한 파일을 읽을 수 없습니다.",
		"files.upload.progressLabel": "{name} 업로드: {percent}%",
		"files.upload.resume": "재개",
		"files.upload.retryFrom": "{message} {location}에서 다시 시도할 수 있습니다.",
		"files.upload.serverBusy": "서버가 이 업로드로 바쁩니다. 나중에 다시 시도하십시오.",
		"files.upload.serverError": "서버 오류.",
		"files.upload.serverStopped": "서버가 업로드를 중지했습니다.",
		"files.upload.statusError": "서버가 {status} 상태로 응답했습니다.",
		"files.upload.stopped": "업로드가 중지되었습니다.",
		"files.upload.title": "업로드",
		"files.upload.transferStartError": "전송을 시작할 수 없습니다.",
		"files.upload.unexpectedAnswer": "서버에서 예기치 않은 응답이 왔습니다.",
		"git.actions.discard": "변경 사항 버리기",
		"git.actions.discardAll": "모든 변경 사항 버리기",
		"git.actions.downloadDiff": "diff 다운로드",
		"git.actions.stage": "스테이징",
		"git.actions.stageAll": "모두 스테이징",
		"git.actions.unstage": "스테이징 해제",
		"git.actions.unstageAll": "모두 스테이징 해제",
		"git.changes.added": "추가됨",
		"git.changes.conflicts": "충돌",
		"git.changes.deleted": "삭제됨",
		"git.changes.modified": "수정됨",
		"git.clipboard.branchCopied": "브랜치를 클립보드에 복사했습니다",
		"git.clipboard.hashCopied": "커밋 hash를 클립보드에 복사했습니다",
		"git.commit.details.author": "작성자",
		"git.commit.details.committer": "커미터",
		"git.commit.details.copy": "클릭하여 복사",
		"git.commit.details.copyBranch": "클릭하여 브랜치 이름 복사",
		"git.commit.details.date": "날짜",
		"git.commit.details.description": "설명",
		"git.commit.details.hash": "해시",
		"git.commit.details.title": "제목",
		"git.commit.details.view": "클릭하여 커밋 상세 보기",
		"git.commit.tooltip.branchTip": "브랜치 끝:",
		"git.commit.tooltip.children": "자식:",
		"git.commit.tooltip.hash": "해시:",
		"git.commit.tooltip.no": "아니요",
		"git.commit.tooltip.none": "없음",
		"git.commit.tooltip.parents": "부모:",
		"git.commit.tooltip.yes": "예",
		"git.commit.view": "커밋 보기",
		"git.errors.loadDiff": "diff를 불러오지 못했습니다",
		"git.errors.loadHistory": "Git 기록을 불러오지 못했습니다",
		"git.errors.network": "네트워크 오류",
		"git.errors.requestStatus": "요청 실패 ({status})",
		"git.index.label": "인덱스",
		"git.index.status.added": "추가됨",
		"git.index.status.deleted": "삭제됨",
		"git.index.status.modified": "수정됨",
		"git.index.uncommittedChanges": "커밋되지 않은 변경 사항",
		"git.log.branchTag": "브랜치 / 태그",
		"git.log.columns.author": "작성자",
		"git.log.columns.hash": "해시",
		"git.log.columns.message": "커밋 메시지",
		"git.log.columns.timestamp": "시간",
		"git.log.graph": "그래프",
		"git.panel.allBranches": "모든 브랜치",
		"git.panel.binaryDiffUnavailable": "바이너리 파일은 diff를 표시할 수 없습니다",
		"git.panel.directory": "Git 디렉터리:",
		"git.panel.directoryMissing": "디렉터리가 더 이상 존재하지 않습니다",
		"git.panel.downloadFile": "파일 다운로드",
		"git.panel.empty": "커밋을 찾을 수 없습니다",
		"git.panel.filterCommits": "커밋 필터링...",
		"git.panel.loading": "Git 기록을 불러오는 중...",
		"git.panel.noChanges": "변경 사항 없음",
		"git.panel.refresh": "git log 새로 고침",
		"git.panel.selectFile": "파일 선택",
		"git.panel.showUntracked": "추적되지 않은 파일 표시",
		"git.panel.switchDirectory": "Git 디렉터리 전환",
		"git.route.commitGone": "커밋 {detail}에 더 이상 접근할 수 없습니다.",
		"git.route.fileGone": "이 보기에서 파일 {detail}에 더 이상 접근할 수 없습니다.",
		"git.route.rootGone": "Git 루트 {detail}에 더 이상 접근할 수 없습니다.",
		"git.route.rootUnavailable": "Git 루트 {detail}에 접근할 수 없습니다.",
		"git.test.author": "작성자",
		"git.test.branch": "브랜치",
		"git.test.columnWidth": "열 너비",
		"git.test.date": "날짜",
		"git.test.filterPlaceholder": "커밋 필터링...",
		"git.test.flipped": "반전됨",
		"git.test.fontSize": "글꼴 {size}px",
		"git.test.message": "메시지",
		"git.test.node": "노드",
		"git.test.options.arrow": "화살표",
		"git.test.options.auroraDark": "Neon Aurora Dark",
		"git.test.options.auroraLight": "Neon Aurora Light",
		"git.test.options.dot": "점",
		"git.test.options.doubleLine": "이중선",
		"git.test.options.line": "선",
		"git.test.options.previewed": "미리보기 (마우스 오버)",
		"git.test.options.rainbowDark": "Rainbow Dark",
		"git.test.options.rainbowLight": "Rainbow Light",
		"git.test.options.ring": "고리",
		"git.test.options.selected": "선택됨",
		"git.test.options.slash": "슬래시",
		"git.test.options.zigzag": "지그재그",
		"git.test.parents": "부모",
		"git.test.rowHeight": "행 높이",
		"git.test.title": "GitLog 테스트",
		"help.changelog.errors.fetch": "changelog를 가져오지 못했습니다: {status}",
		"help.controls.learnMore": "자세히 알아보기",
		"help.dialog.dontShowAgain": "다시 표시하지 않음",
		"help.dialog.loadError": "도움말 콘텐츠를 불러오지 못했습니다.",
		"help.dialog.loading": "불러오는 중…",
		"help.entries.artifactWidgets.title": "아티팩트 위젯",
		"help.entries.browserTab.title": "브라우저 탭",
		"help.entries.externalMcp.title": "외부 MCP",
		"help.entries.externalUrl.title": "어디서나 TwiCC에 접속하기",
		"help.entries.layoutDocks.title": "세션 레이아웃 구성하기",
		"help.entries.modelEffortScore.title": "모델 × 추론 강도 점수",
		"help.entries.openrouter.title": "OpenRouter",
		"help.entries.peers.title": "피어 메시징",
		"help.entries.projectless.title": "프로젝트 없는 세션",
		"help.entries.projects.title": "프로젝트 작업하기",
		"help.entries.sharing.title": "공유",
		"help.entries.textToSpeech.title": "음성 읽기",
		"help.entries.timelineSpeech.title": "타임라인 읽기",
		"help.entries.whatAreArtifacts.title": "아티팩트란?",
		"help.entries.workspaces.title": "워크스페이스 작업하기",
		"help.entries.worktrees.title": "워크트리 작업하기",
		"help.externalAccess": "터널 및 원격 접근 안내",
		"help.openrouter": "OpenRouter란?",
		"help.projectless": "프로젝트 없는 세션이란?",
		"help.projects": "프로젝트란?",
		"help.sharing": "공유란?",
		"help.timelineSpeech": "타임라인 읽기는 어떻게 동작합니까?",
		"help.workspaces": "워크스페이스란?",
		"help.worktrees": "워크트리란?",
		"home.allSessions": "전체 {count}개 세션",
		"home.edit.addModule": "모듈 추가",
		"home.edit.homeFull": "이 홈이 가득 찼습니다. 모듈은 최대 {count}개까지 담을 수 있습니다.",
		"home.edit.done": "완료",
		"home.edit.editing": "“{name}” 편집 중",
		"home.edit.height.compact": "간략",
		"home.edit.height.small": "작게",
		"home.edit.height.normal": "보통",
		"home.edit.height.large": "크게",
		"home.edit.height.xlarge": "아주 크게",
		"home.edit.fixedHeightLabel": "높이",
		"home.edit.heightLabel": "최대 높이",
		"home.edit.hint": "모듈을 끌어서 이동할 수 있습니다. 터치 화면에서는 모듈을 먼저 길게 누르십시오.",
		"home.edit.moveModule": "{name} 이동: 열 {column}, {count}개 중 {position}번째. 끌어서 옮기거나 화살표 키(왼쪽/오른쪽으로 열 변경), Home, End 키를 사용하십시오.",
		"home.edit.moved": "열 {column}, {count}개 중 {position}번째로 이동했습니다.",
		"home.edit.removeModule": "{name} 제거",
		"home.edit.spanColumns": "열 {count}개",
		"home.edit.spanFull": "전체 너비",
		"home.edit.toolbar": "홈 편집 도구",
		"home.edit.maxColumns": "최대 열 수",
		"home.edit.maxColumnsOption": "최대 {count}개 열",
		"home.empty.message": "이 홈에는 아직 모듈이 없습니다.",
		"home.manage.copyAction": "복사",
		"home.manage.copyHint": "복사본은 사용자 지정 홈이므로 모듈을 배치할 수 있습니다.",
		"home.manage.copyName": "{name} (복사본)",
		"home.manage.copyNameNumbered": "{name} (복사본 {number})",
		"home.manage.copyTitle": "“{name}” 복사",
		"home.manage.createTitle": "새 홈",
		"home.manage.namePlaceholder": "내 홈",
		"home.manage.nameRequired": "이름을 입력하십시오.",
		"home.manage.nameTaken": "같은 이름의 홈이 이미 있습니다.",
		"home.manage.renameTitle": "홈 이름 변경",
		"home.manage.saveFailed": "홈을 저장하지 못했습니다.",
		"home.menuStats.graphTooltip": "주당 메시지 턴 수",
		"home.menuStats.mostActive": "이번 주 가장 활발한 프로젝트:",
		"home.menuStats.open": "통계 보기",
		"home.menuStats.running": "{count}개 실행 중",
		"home.menuStats.sessions": "세션",
		"home.menuStats.thisWeek": "이번 주",
		"home.menuStats.totalCost": "총 비용",
		"home.menuStats.turns": "턴",
		"home.menuStats.worktrees": "워크트리 {count}개",
		"home.modules.active.label": "활성 세션",
		"home.modules.attention.label": "확인이 필요함",
		"home.modules.bookmarks.everywhere": "모든 범위",
		"home.modules.bookmarks.label": "북마크한 아티팩트",
		"home.modules.composer.current": "입력창에 있음",
		"home.modules.composer.drafts": "초안 {count}개",
		"home.modules.composer.label": "입력창",
		"home.modules.drafts.label": "초안",
		"home.modules.composer.newProjectlessSession": "새 {target} 세션",
		"home.modules.composer.newSessionIn": "{target}에 새 세션",
		"home.modules.composer.projectless": "프로젝트 없는 세션",
		"home.modules.peerInbox.label": "피어 받은편지함",
		"home.modules.peerInbox.viewAll": "피어 받은편지함 전체 열기",
		"home.modules.pinned.label": "고정된 세션",
		"home.modules.projectless.label": "프로젝트 없는 세션",
		"home.modules.projectless.viewAll": "프로젝트 없는 세션 모두 보기",
		"home.modules.shares.label": "공유 링크",
		"home.modules.shares.viewAll": "공유 링크 모두 열기",
		"home.modules.projects.label": "프로젝트",
		"home.modules.quotaDetails.label": "사용량 할당량 상세",
		"home.modules.quotas.label": "사용량 할당량",
		"home.modules.recent.empty": "아직 세션이 없습니다.",
		"home.modules.recent.label": "최근 세션",
		"home.modules.statistics.label": "통계",
		"home.modules.timeline.label": "타임라인",
		"home.modules.timeline.viewAll": "타임라인 전체 보기",
		"home.modules.widget.label": "위젯",
		"home.modules.workspaces.label": "워크스페이스",
		"home.official.classic": "기본 홈",
		"home.official.complete": "전체 홈",
		"home.projects.loadError": "프로젝트를 불러오지 못했습니다",
		"home.projects.loading": "프로젝트를 불러오는 중...",
		"home.switcher.copy": "복사본 만들기",
		"home.switcher.create": "새 홈",
		"home.switcher.customize": "복사본 사용자 지정",
		"home.switcher.defaultTag": "기본",
		"home.switcher.edit": "이 홈 편집",
		"home.switcher.homes": "홈",
		"home.switcher.manage": "홈 관리",
		"home.switcher.rename": "이름 변경",
		"home.switcher.setDefault": "기본 홈으로 지정",
		"home.welcome": "TwiCC에 오신 것을 환영합니다",
		"json.human.allowAll": "모두 허용",
		"json.human.binaryBlob": "‘바이너리 blob’",
		"json.human.diffLabel": "{label} diff:",
		"json.human.diffMode": "diff 모드",
		"json.human.no": "아니요",
		"json.human.oldNewMode": "이전/신규 모드",
		"json.human.oldNewValues": "이전/신규 값",
		"json.node.items": "[{count}개 항목]",
		"json.node.keys": "{'{'}{count}개 키{'}'}",
		"json.test.cases.askQuestion": "AskUserQuestion 도구 (ask_user_question 모드에서 사용자에게 보이는 화면)",
		"json.test.cases.bash": "Bash 도구 (재정의: command → string-code)",
		"json.test.cases.diffPath": "형제 경로 감지: diff 쌍 + file_path (old/new에 대해 auto → string-code)",
		"json.test.cases.edit": "Edit 도구 (diff + 형제 경로에서 언어 감지)",
		"json.test.cases.glob": "Glob 도구",
		"json.test.cases.grep": "Grep 도구",
		"json.test.cases.jsPath": "형제 경로 감지: content + file_path (auto → JS 강조가 적용된 string-code)",
		"json.test.cases.longLine": "긴 한 줄 문자열 (자연스럽게 줄바꿈되어야 함)",
		"json.test.cases.markdown": "markdown 콘텐츠가 포함된 문자열",
		"json.test.cases.multiline": "일반 여러 줄 문자열 (markdown 아님)",
		"json.test.cases.noPath": "형제 경로 감지: path 키 없음 (content는 string-multiline 유지)",
		"json.test.cases.notebook": "NotebookEdit 도구",
		"json.test.cases.read": "Read 도구 (단순)",
		"json.test.cases.rustPath": "형제 경로 감지: content + path (auto → Rust 강조가 적용된 string-code)",
		"json.test.cases.scalars": "스칼라 및 경계 사례",
		"json.test.cases.todoWrite": "TodoWrite 도구",
		"json.test.cases.unknown": "중첩 객체가 있는 알 수 없는 MCP 도구",
		"json.test.cases.unknownPath": "형제 경로 감지: 알 수 없는 확장자 (auto → string-code, 강조 없음)",
		"json.test.cases.webFetch": "WebFetch 도구",
		"json.test.cases.webSearch": "WebSearch 도구",
		"json.test.cases.write": "Write 도구 (재정의: content → string-code, 형제 경로에서 언어 감지)",
		"json.test.description": "JsonHumanView 컴포넌트로 다양한 JSON 구조 렌더링",
		"json.test.raw": "원본 JSON",
		"json.test.rawLive": "원본 JSON (실시간)",
		"json.test.read": "읽기",
		"json.test.title": "JsonHumanView 테스트 페이지",
		"json.toolbar.sideBySide": "나란히 보기",
		"json.toolbar.wrap": "줄바꿈",
		"json.viewer.hideComments": "댓글 숨기기",
		"json.viewer.showComments": "댓글 표시",
		"json.viewer.toggleComments": "댓글 표시 전환",
		"json.viewer.disableWrap": "줄바꿈 끄기",
		"json.viewer.enableWrap": "줄바꿈 켜기",
		"markdown.linkMenu.openInArtifacts": "아티팩트 탭에서 열기",
		"markdown.linkMenu.openInFiles": "파일 탭에서 열기",
		"markdown.linkMenu.openInTwicc": "TwiCC에서 열기",
		"markdown.linkMenu.share": "링크 공유…",
		"markdown.linkMenu.shareFailed": "링크를 공유하지 못했습니다",
		"markdown.media.image": "이미지",
		"markdown.media.mermaid": "Mermaid 다이어그램",
		"markdown.media.renderFailed": "다이어그램을 렌더링하지 못했습니다",
		"markdown.toc.title": "목차",
		"markdown.toc.untitled": "제목 없음",
		"markdown.tools.copy.code.failed": "코드를 복사하지 못했습니다",
		"markdown.tools.copy.code.success": "코드를 클립보드에 복사했습니다",
		"markdown.tools.copy.link.failed": "링크를 복사하지 못했습니다",
		"markdown.tools.copy.link.success": "링크를 클립보드에 복사했습니다",
		"markdown.tools.copy.markdown.failed": "markdown을 복사하지 못했습니다",
		"markdown.tools.copy.markdown.success": "Markdown을 클립보드에 복사했습니다",
		"markdown.tools.copy.quote.failed": "인용문을 복사하지 못했습니다",
		"markdown.tools.copy.quote.success": "인용문을 클립보드에 복사했습니다",
		"markdown.tools.copyCode": "코드 복사",
		"markdown.tools.copyQuote": "인용문 복사",
		"markdown.tools.copyRaw": "원본 markdown 복사",
		"markdown.tools.hideActions": "작업 숨기기",
		"markdown.tools.label": "Markdown 도구",
		"markdown.tools.renderFailed": "이 markdown 블록을 렌더링하지 못했습니다",
		"markdown.tools.showActions": "작업 표시",
		"markdown.tools.showRaw": "원본 markdown 표시",
		"markdown.tools.showRendered": "렌더링된 markdown 표시",
		"markdown.tools.wrap": "줄바꿈 켜기/끄기",
		"mcp.connection.accessWarning": "{access} 이 연결은 TwiCC 데이터를 읽고 변경하고, 메시지를 보내고, 세션과 공유를 관리할 수 있습니다.",
		"mcp.connection.authorize": "승인",
		"mcp.connection.claimedNameHint": "메시지 헤더에 사용됩니다. 클라이언트가 선언한 이름입니다 — 확인하거나 변경하거나 지우십시오.",
		"mcp.connection.clientId": "클라이언트 ID",
		"mcp.connection.created": "생성일",
		"mcp.connection.detailsTitle": "MCP 연결 상세",
		"mcp.connection.expires": "만료",
		"mcp.connection.externalClient": "외부 MCP 클라이언트",
		"mcp.connection.externalPlaceholder": "외부 MCP",
		"mcp.connection.fullAccess": "전체 접근 권한.",
		"mcp.connection.help": "외부 MCP란?",
		"mcp.connection.lastUsed": "마지막 사용",
		"mcp.connection.name": "연결 이름 (선택 사항)",
		"mcp.connection.notUsed": "아직 사용되지 않음",
		"mcp.connection.redirectUrl": "리디렉션 URL",
		"mcp.connection.refuse": "거절",
		"mcp.connection.requested": "요청일",
		"mcp.connection.reviewTitle": "MCP 연결 검토",
		"mcp.connection.revoke": "해지",
		"mcp.connection.state.active": "활성",
		"mcp.connection.state.awaitingOauth": "OAuth 완료 대기 중",
		"mcp.connection.state.revoked": "해지됨",
		"mcp.connection.status": "상태",
		"mcp.connection.unnamedHint": "메시지 헤더에 사용됩니다. 이름이 없으면 \"외부 MCP를 통한 메시지\"로 표시됩니다.",
		"mcp.connection.verificationCode": "연결 중인 브라우저의 인증 코드",
		"mcp.manager.address": "MCP 주소: {address}",
		"mcp.manager.addressRequired": "외부 MCP가 비활성화되어 있습니다 — 먼저 설정 › 외부 MCP에서 MCP 주소를 설정하십시오.",
		"mcp.manager.awaitingApproval": "승인 대기 중",
		"mcp.manager.details": "상세",
		"mcp.manager.empty": "아직 MCP 연결이 없습니다.",
		"mcp.manager.enableRequired": "외부 MCP가 꺼져 있습니다 — 새 연결을 받으려면 설정 › 외부 MCP에서 켜십시오.",
		"mcp.manager.externalClient": "외부 MCP 클라이언트",
		"mcp.manager.keep": "유지",
		"mcp.manager.pendingRequests": "대기 중인 요청",
		"mcp.manager.requestToast": "MCP 연결 요청",
		"mcp.manager.review": "검토",
		"mcp.manager.revoke": "해지",
		"mcp.manager.revokeWarning": "이 연결을 즉시 해지하고 다음 요청을 거부합니다. 이미 실행 중인 작업은 취소하지 않습니다.",
		"mcp.manager.securityToast": "OAuth 남용 의심",
		"mcp.manager.tag.active": "활성",
		"mcp.manager.tag.connecting": "연결 중",
		"mcp.manager.tag.pending": "대기 중",
		"mcp.manager.tag.revoked": "해지됨",
		"mcp.manager.title": "MCP 연결",
		"mcp.protection.counts": "최근 5분 동안 기록된 내용 — 등록 시도: {registrations}; 인증 시도: {authorizations}; 거절: {rejections}; 네트워크 소스: {sources}.",
		"mcp.protection.disabled": "외부 MCP 접근이 꺼져 있습니다. 재개하려면 설정에서 켜십시오.",
		"mcp.protection.dismiss": "알림 닫기",
		"mcp.protection.ended": "임시 보호가 종료되었습니다. 새 연결을 다시 사용할 수 있습니다.",
		"mcp.protection.paused": "새 등록과 인증 요청이 약 {count}분 동안 일시 중지됩니다. 기존 연결, 토큰 갱신, 이미 진행 중인 요청은 계속 사용할 수 있습니다.",
		"mcp.protection.sampleLimited": "트래픽이 기록 한도를 초과했습니다. 집계 값은 하한값입니다.",
		"mcp.protection.suspend": "모든 외부 접근 일시 중지",
		"mcp.protection.suspendHint": "권한 부여는 유지됩니다. 재개하려면 외부 접근을 직접 다시 켜십시오.",
		"mcp.protection.title": "OAuth 남용 의심",
		"mcp.securityToast.paused": "새 OAuth 요청이 일시적으로 중지되었습니다. MCP 연결에서 경고를 검토하십시오.",
		"mcp.settings.acceptClients": "외부 MCP 클라이언트 허용",
		"mcp.settings.copy": "복사",
		"mcp.settings.copyError": "MCP URL을 복사할 수 없습니다. 직접 선택해서 복사하십시오.",
		"mcp.settings.endpoint": "MCP 엔드포인트",
		"mcp.settings.endpointHint": "이 URL을 외부 MCP 클라이언트에 제공하십시오.",
		"mcp.settings.externalAccess": "외부 접근",
		"mcp.settings.introduction": "외부 MCP 클라이언트를 이 TwiCC 인스턴스에 연결합니다. 내부 에이전트는 자동 접근 권한을 유지합니다.",
		"mcp.settings.manage": "연결 관리",
		"mcp.settings.passwordRequired": "외부 MCP에는 TwiCC 비밀번호가 필요합니다. 외부 접근을 켜기 전에 비밀번호를 설정하고 TwiCC를 다시 시작하십시오.",
		"mcp.settings.revokeHint": "위의 URL이 필요합니다. 해당 URL을 변경하거나 접근을 끄면 기존 연결이 해지됩니다.",
		"mcp.settings.title": "외부 MCP",
		"mcp.settings.url": "전용 MCP URL",
		"mcp.settings.urlHint": "외부 MCP 클라이언트가 사용할 주소입니다. {path} 없이 HTTPS 오리진만 입력하십시오. 외부, 공유, 피어 주소와 다른 전용 호스트 이름을 사용하십시오. 이 호스트 이름은 MCP와 해당 OAuth 엔드포인트만 제공하며, TwiCC 인터페이스는 이 주소로 접근할 수 없습니다. 호스트는 시스템 간 통신이 가능해야 합니다. 터널 수준의 접근 차단(예: 이메일이나 Google 계정을 요구하는 Cloudflare Access)이 있으면 MCP 연결이 차단됩니다. 이런 차단이 없는 공개 호스트 이름을 사용하십시오. TwiCC는 OAuth로 MCP 접근을 보호하며, 각 연결마다 사용자의 승인을 요구합니다.",
		"mcp.toast.externalClient": "외부 MCP 클라이언트",
		"mcp.toast.hint": "요청을 검토하여 인증 코드를 입력하십시오.",
		"mcp.toast.request": "{client}에서 TwiCC 접근을 요청합니다",
		"media.attachments.openLabel": "아티팩트 탭에서 {name} 열기",
		"media.attachments.previewLabel": "{name} 미리보기",
		"media.attachments.remove": "제거",
		"media.attachments.removeLabel": "{name} 제거",
		"media.attachments.retryLabel": "{name} 업로드 다시 시도",
		"media.attachments.uploadFailed": "업로드 실패",
		"media.attachments.uploadLabel": "{name} 업로드",
		"media.preview.image": "이미지",
		"media.preview.next": "다음 (오른쪽 화살표)",
		"media.preview.openLink": "링크 열기",
		"media.preview.position": "{name} ({position}/{total})",
		"media.preview.previous": "이전 (왼쪽 화살표)",
		"media.preview.title": "미리보기",
		"navigation.android.active": "활성",
		"navigation.android.browser": "브라우저에서 열기",
		"navigation.android.copyUrl": "현재 URL 복사",
		"navigation.android.forceRefresh": "페이지 다시 로드 (캐시 우회)",
		"navigation.android.manage": "인스턴스 관리",
		"navigation.android.menu": "Android 앱 메뉴",
		"navigation.android.refresh": "새로 고침",
		"navigation.android.refreshHint": "이 페이지를 다시 로드하고 리소스 캐시를 우회합니다. 로그인과 환경설정은 그대로 유지됩니다. 저장하지 않은 텍스트는 손실될 수 있습니다.",
		"navigation.android.refreshQuestion": "강제 새로 고침?",
		"navigation.android.reload": "페이지 다시 로드",
		"navigation.android.serverHome": "서버 홈",
		"navigation.android.unsupportedState": "지원하지 않는 Android 앱 상태입니다.",
		"navigation.android.urlCopied": "URL을 복사했습니다",
		"navigation.ariaLabel": "기본 탐색",
		"navigation.artifacts": "아티팩트",
		"navigation.backToProjects": "프로젝트 목록으로 돌아가기",
		"navigation.cancelSpeechRequest": "음성 읽기 요청 취소",
		"navigation.closeSidebar": "사이드바 닫기 (Alt+Shift+B)",
		"navigation.commandCategories.creation": "생성",
		"navigation.commandCategories.display": "표시",
		"navigation.commandCategories.layout": "레이아웃",
		"navigation.commandCategories.navigation": "탐색",
		"navigation.commandCategories.providerDefaults": "{provider} 기본값",
		"navigation.commandCategories.session": "세션",
		"navigation.commandCategories.terminal": "터미널",
		"navigation.commandCategories.ui": "UI",
		"navigation.commandPalette": "명령 팔레트 열기 ({shortcut})",
		"navigation.commandPalettePlain": "명령 팔레트 열기",
		"navigation.commands.allProjects": "모든 프로젝트로 이동",
		"navigation.commands.archiveCurrentProject": "현재 프로젝트 보관",
		"navigation.commands.archiveCurrentWorkspace": "현재 워크스페이스 보관",
		"navigation.commands.archiveProject": "프로젝트 보관…",
		"navigation.commands.archiveWorkspace": "워크스페이스 보관…",
		"navigation.commands.artifacts": "아티팩트 목록으로 이동",
		"navigation.commands.artifactsTab": "아티팩트 탭으로 전환",
		"navigation.commands.browserTab": "브라우저 탭으로 전환",
		"navigation.commands.chatTab": "채팅 탭으로 전환",
		"navigation.commands.checkGitFailed": "이 폴더가 Git 저장소인지 확인하지 못했습니다.",
		"navigation.commands.colorScheme": "색상 구성 변경…",
		"navigation.commands.decreaseFont": "글꼴 크기 줄이기",
		"navigation.commands.defaultChrome": "기본 Claude in Chrome MCP 변경…",
		"navigation.commands.defaultContext": "기본 컨텍스트 크기 변경…",
		"navigation.commands.defaultEffort": "기본 추론 강도 변경…",
		"navigation.commands.defaultFast": "기본 빠른 모드 변경…",
		"navigation.commands.defaultModel": "기본 모델 변경…",
		"navigation.commands.defaultPermission": "기본 권한 모드 변경…",
		"navigation.commands.defaultPermissionUntrusted": "기본 권한 모드 변경 (신뢰하지 않음)…",
		"navigation.commands.defaultProvider": "기본 공급자 변경…",
		"navigation.commands.defaultThinking": "기본 사고 변경…",
		"navigation.commands.displayConversation": "대화",
		"navigation.commands.displayDetailed": "상세",
		"navigation.commands.displayMode": "표시 모드 변경…",
		"navigation.commands.displaySimplified": "간단히",
		"navigation.commands.editCurrentProject": "현재 프로젝트 편집",
		"navigation.commands.editCurrentWorkspace": "현재 워크스페이스 편집",
		"navigation.commands.editProject": "프로젝트 편집…",
		"navigation.commands.editWorkspace": "워크스페이스 편집…",
		"navigation.commands.filesTab": "파일 탭으로 전환",
		"navigation.commands.gitTab": "Git 탭으로 전환",
		"navigation.commands.help": "도움말 페이지 열기…",
		"navigation.commands.home": "홈으로 이동",
		"navigation.commands.increaseFont": "글꼴 크기 늘리기",
		"navigation.commands.mainTerminal": "메인",
		"navigation.commands.managePeers": "피어 관리",
		"navigation.commands.manageShares": "공유 링크 관리",
		"navigation.commands.manageWorkspaces": "워크스페이스 관리",
		"navigation.commands.newCurrentSession": "현재 프로젝트에 새 세션",
		"navigation.commands.newProjectlessSession": "프로젝트 없는 세션 새로 만들기",
		"navigation.commands.newProject": "새 프로젝트",
		"navigation.commands.newSession": "새 세션 만들기…",
		"navigation.commands.newSessionInTarget": "{target}에 새 세션",
		"navigation.commands.newSessionTarget": "새 세션 위치",
		"navigation.commands.newWorkspace": "새 워크스페이스",
		"navigation.commands.newWorktreeSession": "새 워크트리에 새 세션…",
		"navigation.commands.nextTerminal": "다음 터미널로 이동",
		"navigation.commands.nextWorkflow": "다음 워크플로로 이동",
		"navigation.commands.noGitRepository": "이 폴더에서 Git 저장소를 찾지 못했습니다.",
		"navigation.commands.orchestrationTab": "오케스트레이션 탭으로 전환",
		"navigation.commands.peerInbox": "피어 받은편지함 열기",
		"navigation.commands.planTab": "계획 탭으로 전환",
		"navigation.commands.previousTerminal": "이전 터미널로 이동",
		"navigation.commands.previousWorkflow": "이전 워크플로로 이동",
		"navigation.commands.project": "프로젝트로 이동…",
		"navigation.commands.projectFilesTab": "파일 탭으로 전환 (프로젝트)",
		"navigation.commands.projectGitTab": "Git 탭으로 전환 (프로젝트)",
		"navigation.commands.projectTerminalTab": "터미널 탭으로 전환 (프로젝트)",
		"navigation.commands.schemeDark": "다크",
		"navigation.commands.schemeLight": "라이트",
		"navigation.commands.schemeSystem": "시스템",
		"navigation.commands.searchSession": "세션 내 검색…",
		"navigation.commands.searchSessions": "세션 검색…",
		"navigation.commands.session": "세션으로 이동…",
		"navigation.commands.sessions": "세션 목록으로 이동",
		"navigation.commands.settings": "설정 열기",
		"navigation.commands.shareSession": "세션 공유…",
		"navigation.commands.statsTab": "통계 탭으로 전환",
		"navigation.commands.tasksTab": "작업 탭으로 전환",
		"navigation.commands.terminal": "터미널로 이동…",
		"navigation.commands.terminalNumber": "터미널 {number}",
		"navigation.commands.terminalTab": "터미널 탭으로 전환",
		"navigation.commands.timelineTab": "타임라인 탭으로 전환",
		"navigation.commands.toggleActive": "모든 프로젝트의 활성 세션 표시 전환",
		"navigation.commands.toggleArchivedProjects": "보관된 프로젝트 표시 전환",
		"navigation.commands.toggleArchivedSessions": "보관된 세션 표시 전환",
		"navigation.commands.toggleArchivedWorkspaces": "보관된 워크스페이스 표시 전환",
		"navigation.commands.toggleCompact": "세션 목록 간략히 표시 전환",
		"navigation.commands.toggleCosts": "비용 표시 전환",
		"navigation.commands.toggleEditorDiff": "에디터 나란히 보기 diff 전환",
		"navigation.commands.toggleEditorWrap": "에디터 줄 바꿈 전환",
		"navigation.commands.toggleLiveDiff": "라이브 편집 diff 자동 열기 전환",
		"navigation.commands.toggleMeta": "터미널 Option 키(⌥)를 Meta로 사용 전환",
		"navigation.commands.toggleProviderIcons": "공급자 아이콘 표시 전환",
		"navigation.commands.toggleSessionDiff": "세션 나란히 보기 diff 전환",
		"navigation.commands.toggleSessionDiffWrap": "세션 diff 줄 바꿈 전환",
		"navigation.commands.toggleToast": "\"작업 완료\" 토스트 전환",
		"navigation.commands.toggleTree": "오케스트레이션된 세션을 트리로 표시 전환",
		"navigation.commands.unarchiveCurrentProject": "현재 프로젝트 보관 해제",
		"navigation.commands.unarchiveCurrentWorkspace": "현재 워크스페이스 보관 해제",
		"navigation.commands.unarchiveProject": "프로젝트 보관 해제…",
		"navigation.commands.unarchiveWorkspace": "워크스페이스 보관 해제…",
		"navigation.commands.workflow": "워크플로로 이동…",
		"navigation.commands.workflowsTab": "워크플로 탭으로 전환",
		"navigation.commands.workspace": "워크스페이스로 이동…",
		"navigation.commands.writePeer": "피어에게 보내기…",
		"navigation.dragHover.switching": "전환 중...",
		"navigation.home": "홈",
		"navigation.listeningTimeline": "타임라인 읽는 중: {label}",
		"navigation.openSidebar": "사이드바 열기 (Alt+Shift+B)",
		"navigation.peerInbox": "피어 받은편지함",
		"navigation.rail.moreDescendants": "+{count}개 더",
		"navigation.search": "전체 텍스트 검색 ({shortcut})",
		"navigation.searchPlain": "전체 텍스트 검색",
		"navigation.sidebar.thresholdCompact": "{duration} +",
		"navigation.stopSpeech": "소리 내어 읽기 중지",
		"navigation.timeline": "모든 프로젝트 타임라인",
		"peer.common.unnamedInstance": "이름 없는 인스턴스",
		"peer.compose.answeredMessage": "답장하는 메시지",
		"peer.compose.discard": "버리기",
		"peer.compose.discardConfirmation": "이 메시지를 버리시겠습니까? 아무것도 저장되지 않습니다.",
		"peer.compose.errors.contentRequired": "제목과 메시지를 모두 입력해야 합니다.",
		"peer.compose.errors.peerRequired": "피어를 선택하십시오.",
		"peer.compose.errors.request": "요청에 실패했습니다.",
		"peer.compose.keepOpen": "열어 두기 — 아직 결정을 기다리고 있습니다",
		"peer.compose.keepWriting": "계속 작성",
		"peer.compose.manualHint": "텍스트만 전송되며 내 이름으로 표시됩니다. 첨부 파일은 없고, 창을 닫으면 아무것도 유지되지 않습니다. 첨부 파일이 필요하거나 메시지 작성을 맡기려면 에이전트에게 보내 달라고 요청하십시오.",
		"peer.compose.markDone": "완료로 표시 — 직접 처리했으며 에이전트가 필요하지 않습니다",
		"peer.compose.message": "메시지",
		"peer.compose.messagePlaceholder": "작성한 그대로 전송됩니다 — 받는 쪽에서 직접 보낸 것으로 표시됩니다",
		"peer.compose.noActivePeer": "메시지를 보낼 활성 피어가 없습니다.",
		"peer.compose.noProject": "없음",
		"peer.compose.peer": "피어",
		"peer.compose.projectHint": "선택 사항 — 이 메시지가 받은편지함에서 어느 프로젝트로 집계될지",
		"peer.compose.refuse": "거절",
		"peer.compose.replyToMessage": "상대 메시지에 대한 답장",
		"peer.compose.replyToTitle": "상대의 {title}에 대한 답장",
		"peer.compose.send": "보내기",
		"peer.compose.subject": "제목",
		"peer.compose.subjectPlaceholder": "이메일 제목처럼 한 줄로",
		"peer.compose.title": "피어에게 메시지 보내기",
		"peer.help.label": "피어 메시징이란?",
		"peer.inbox.allPeers": "모든 피어",
		"peer.inbox.allProjects": "모든 프로젝트",
		"peer.inbox.awaitingReview": "검토를 기다리는 받은 메시지",
		"peer.inbox.filter": "메시지 필터…",
		"peer.inbox.history": "기록",
		"peer.inbox.manage": "피어 관리",
		"peer.inbox.newMessage": "새 메시지",
		"peer.inbox.pendingRequests": "대기 중 요청",
		"peer.inbox.purgedAttachmentCount": "{count} (정리됨)",
		"peer.inbox.resultLimit": "처음 200개 결과만 표시합니다. 필터를 조정해 검색 범위를 좁히십시오.",
		"peer.inbox.reviewInManager": "관리자에서 검토",
		"peer.inbox.searchError": "피어 메시지를 검색하지 못했습니다.",
		"peer.inbox.searching": "검색 중…",
		"peer.inbox.title": "피어 받은편지함",
		"peer.manager.accept": "수락",
		"peer.manager.addPeer": "피어 추가",
		"peer.manager.broken.addressChanged": "로컬 주소가 변경되었습니다",
		"peer.manager.broken.addressDisabled": "로컬 주소가 비활성화되었습니다",
		"peer.manager.broken.credentials": "원격 자격 증명이 거부되었습니다",
		"peer.manager.codeConfirmed": "코드 확인됨 ✓",
		"peer.manager.codePlaceholder": "6자리 코드",
		"peer.manager.confirmRename": "확인",
		"peer.manager.crossedHint": "양쪽에서 요청을 보냈습니다. 상대가 알려 주는 코드도 함께 입력하십시오.",
		"peer.manager.crossedReconnectHint": "양쪽 인스턴스에 보낸 재연결이 표시되면 한쪽을 취소하고 다른 쪽을 다시 시도하십시오.",
		"peer.manager.disabledHint": "피어 메시징이 비활성화되어 있습니다. 먼저 설정 › 피어에서 주소를 설정하십시오.",
		"peer.manager.enterCodeHint": "상대가 알려 주는 코드를 입력하십시오.",
		"peer.manager.errors.code": "상대가 알려 주는 6자리 코드를 입력하십시오.",
		"peer.manager.errors.nameAddressRequired": "이름과 주소를 모두 입력해야 합니다.",
		"peer.manager.inbox": "받은편지함",
		"peer.manager.incomingRequests": "받은 요청",
		"peer.manager.keep": "유지",
		"peer.manager.localName": "이 피어의 로컬 이름",
		"peer.manager.namePlaceholder": "이름 (예: David)",
		"peer.manager.noPeers": "아직 피어가 없습니다.",
		"peer.manager.ownAddress": "내 주소: {address}",
		"peer.manager.ownAddressNamed": "내 주소: {address} · 표시 이름 {name}",
		"peer.manager.reconnect": "다시 연결",
		"peer.manager.refuse": "거절",
		"peer.manager.reload": "피어 다시 로드",
		"peer.manager.remoteAcceptedWarning": "원격에서 수락했지만 코드 확인이 아직 끝나지 않았습니다. 이 관계를 신뢰하기 전에 상대에게 확인하십시오.",
		"peer.manager.remove": "제거",
		"peer.manager.removeRequest": "이 대기 중 요청을 제거하시겠습니까?",
		"peer.manager.revoke": "해지",
		"peer.manager.revokeHint": "관계를 조용히 해지하고 메시지 기록은 유지합니다. 피어는 다음 자격 증명 요청에서 거부됩니다.",
		"peer.manager.sendMessage": "메시지 보내기",
		"peer.manager.sendRequest": "요청 보내기",
		"peer.manager.sentRequests": "보낸 요청",
		"peer.manager.shareCodeHint": "신뢰하는 채널로 요청자에게 이 코드를 알려 주십시오. 상대가 코드를 확인하면 수락할 수 있습니다.",
		"peer.manager.sort.created": "생성일",
		"peer.manager.sort.label": "정렬 기준",
		"peer.manager.sort.name": "이름",
		"peer.manager.sort.recent": "최근 상호작용",
		"peer.manager.state.active": "활성",
		"peer.manager.state.broken": "끊김",
		"peer.manager.state.revoked": "해지됨",
		"peer.manager.title": "피어",
		"peer.manager.unknownResult": "요청 결과를 알 수 없습니다. 피어를 다시 로드해 현재 서버 상태를 확인하십시오.",
		"peer.manager.unnamed": "이름 없음",
		"peer.manager.verified": "확인됨 ✓",
		"peer.manager.verify": "확인",
		"peer.message.status.delivered": "전달됨",
		"peer.message.status.done": "완료됨",
		"peer.message.status.failed": "실패",
		"peer.message.status.pending": "대기 중",
		"peer.message.status.refused": "거절됨",
		"peer.review.agentNote": "에이전트에게 남길 메시지 (선택)",
		"peer.review.agentNotePlaceholder": "피어 메시지 옆에 함께 전달되며 내가 쓴 것으로 표시됩니다",
		"peer.review.alreadyDelivered": "이미 전달된 메시지입니다. 다시 전달해도 됩니다.",
		"peer.review.alreadyResolved": "이 메시지는 이미 {status} 상태입니다. 그래도 전달할 수 있으며, 보낸 쪽에는 처음 알려진 응답이 유지됩니다.",
		"peer.review.attachmentPrompt": "첨부 파일 {count}개가 총 {size}로 용량이 큽니다. 불러오시겠습니까?",
		"peer.review.attachmentsFailed": "첨부 파일을 불러오지 못했습니다.",
		"peer.review.attachmentsNotLoaded": "첨부 파일을 불러오지 않았습니다.",
		"peer.review.attachProject": "프로젝트에 첨부",
		"peer.review.createMessage": "초안 메시지 만들기",
		"peer.review.createSession": "초안 세션 만들기",
		"peer.review.delivering": "전달 중…",
		"peer.review.deliveryHint": "전달은 아무것도 보내지 않습니다. 메시지가 선택한 세션(기존 세션 또는 새 초안)의 입력창에 들어가며, 내용을 검토하고 필요하면 수정한 뒤 직접 보내십시오.",
		"peer.review.directReplyHint": "직접 작성한 메시지에 대한 답장이라 제안할 세션이 없습니다. 원하는 세션을 선택하거나 새 세션으로 전달하십시오.",
		"peer.review.doneStatus": "완료",
		"peer.review.doNotLoad": "불러오지 않음",
		"peer.review.doNotRender": "렌더링하지 않음",
		"peer.review.errors.delivery": "TwiCC가 입력창을 준비하지 못했습니다. 아무것도 전달되지 않았고 메시지 상태도 바뀌지 않았습니다. 이 세션이나 다른 세션에서 다시 시도할 수 있습니다. 계속 실패하면 “직접 답장”을 사용해 {peer}에게 다시 보내 달라고 요청하십시오.",
		"peer.review.errors.load": "메시지를 불러오지 못했습니다.",
		"peer.review.errors.loadNetwork": "메시지를 불러오지 못했습니다. 서버에 연결할 수 있습니까?",
		"peer.review.errors.network": "네트워크 오류 — 서버에 연결하지 못했습니다.",
		"peer.review.errors.noProvider": "활성 공급자가 없습니다. 계속하려면 공급자를 활성화하십시오.",
		"peer.review.errors.timeout": "요청이 제때 완료되지 않았습니다. 새로 고친 후 다시 시도하십시오.",
		"peer.review.existingSession": "기존 세션으로 전달",
		"peer.review.inProjectLabel": "프로젝트",
		"peer.review.keep": "유지",
		"peer.review.largeMessage": "이 메시지는 용량이 큽니다({size}). 렌더링하시겠습니까?",
		"peer.review.loadAttachments": "첨부 파일 불러오기",
		"peer.review.loading": "메시지 불러오는 중…",
		"peer.review.loadingAttachments": "첨부 파일 불러오는 중…",
		"peer.review.lostAttachments": "첨부 파일 {count}개가 정리되어 새로 전달하면 텍스트만 포함됩니다.",
		"peer.review.sendFailed": "이 메시지가 {peer}에게 전달되지 않았습니다.",
		"peer.review.sendFailedReason": "이유: {reason}",
		"peer.review.retrySend": "전송 다시 시도",
		"peer.review.retryHint": "같은 메시지를 다시 보냅니다. 이미 도착했다면 {peer}는 두 번 받지 않습니다.",
		"peer.review.retryPeerInactive": "지금 이 피어는 메시지를 받지 않습니다. 이 메시지를 다시 보내려면 설정 › 피어에서 다시 연결하십시오.",
		"peer.review.retryPurged": "첨부 파일이 삭제되었습니다. 이 메시지는 다시 보낼 수 없습니다.",
		"peer.review.markDone": "답장 없이 완료로 표시",
		"peer.review.marking": "표시 중…",
		"peer.review.newSession": "새 세션으로 전달",
		"peer.review.nextAction": "다음 단계는?",
		"peer.review.noProject": "없음",
		"peer.review.notRendered": "메시지를 렌더링하지 않았습니다.",
		"peer.review.openTitle": "“{title}” 열기",
		"peer.review.pickAction": "작업 선택…",
		"peer.review.pickSessionFirst": "(먼저 세션을 선택하십시오)",
		"peer.review.preparingSelection": "세션 선택 준비 중…",
		"peer.review.projectFromConversation": "대화에서 확인된 프로젝트 {project}",
		"peer.review.purgedAttachments": "첨부 파일 {count}개 — 바이트가 정리됨.",
		"peer.review.refuse": "거절",
		"peer.review.refuseConfirmation": "이 메시지를 거절하시겠습니까? 보낸 쪽에는 거절로 표시됩니다.",
		"peer.review.refusedStatus": "거절됨",
		"peer.review.refuseMessage": "이 메시지 거절",
		"peer.review.refuseWithExplanation": "이유를 설명하려면 위 작업 목록에서 {reply} 항목을 선택한 뒤 거기서 {refuse} 항목을 고르십시오.",
		"peer.review.refusing": "거절 중…",
		"peer.review.render": "메시지 렌더링",
		"peer.review.renderFailed": "메시지를 렌더링하지 못했습니다.",
		"peer.review.rendering": "메시지 렌더링 중…",
		"peer.review.replyManually": "직접 답장",
		"peer.review.showTitle": "“{title}” 표시",
		"peer.review.threadUnavailable": "이 메시지는 스레드에 속해 있지만 해당 세션을 선택할 수 없습니다. 다른 세션을 선택하거나 새 세션으로 전달하십시오.",
		"peer.review.title": "피어 메시지",
		"peer.review.tryAgain": "다시 시도",
		"peer.routing.deliveredToSession": "세션으로 전달됨",
		"peer.routing.fromConversation": "대화에서",
		"peer.routing.inProject": "{project}에서",
		"peer.routing.peerUser": "{peer} 사용자가 직접 작성",
		"peer.routing.project": "프로젝트",
		"peer.routing.receivedFrom": "{peer}에게 받음",
		"peer.routing.replyToTheir": "상대 메시지에 대한 답장",
		"peer.routing.replyToYour": "내 메시지에 대한 답장",
		"peer.routing.sentFromSession": "세션에서 보냄",
		"peer.routing.sentTo": "{peer}에게 보냄",
		"peer.routing.session": "세션",
		"peer.routing.you": "내가 직접 작성",
		"peer.toast.keepUnread": "읽지 않음으로 유지",
		"peer.toast.later": "나중에",
		"peer.toast.openInbox": "받은편지함에서 열기",
		"peer.toast.pairRequest": "{peer}에서 내 인스턴스와 페어링을 요청했습니다",
		"peer.toast.review": "검토",
		"peer.toast.reviewHint": "요청을 검토하면 인증 코드를 볼 수 있습니다.",
		"peer.toast.session": "세션 {session}",
		"peer.toast.sessionInProject": "{project}의 세션 {session}",
		"peer.toast.unnamedInstance": "인스턴스",
		"preview.selection.clear": "선택 해제",
		"preview.selection.clickHint": "요소를 클릭해 댓글 남기기",
		"preview.selection.firstChild": "첫 번째 자식 선택",
		"preview.selection.nextSibling": "다음 형제 선택",
		"preview.selection.parent": "부모 선택",
		"preview.selection.previousSibling": "이전 형제 선택",
		"preview.selection.tapHint": "요소를 탭해 댓글 남기기",
		"preview.tools.hide": "도구 숨기기",
		"preview.tools.title": "도구",
		"preview.viewport.customSize": "사용자 지정 크기",
		"preview.viewport.exitResponsive": "반응형 모드 종료",
		"preview.viewport.pan": "이동 모드 — 드래그, 스와이프, 스크롤로 기기 화면을 옮깁니다. 켜져 있는 동안 페이지는 클릭을 받지 않습니다.",
		"preview.viewport.presets.desktop": "데스크톱",
		"preview.viewport.presets.laptop": "노트북",
		"preview.viewport.presets.largeLaptop": "노트북 L",
		"preview.viewport.swapDimensions": "너비와 높이 바꾸기",
		"preview.viewport.title": "뷰포트",
		"preview.viewport.zoomFit": "페인에 맞춤 — 기기 전체를 항상 표시",
		"preview.viewport.zoomIn": "확대",
		"preview.viewport.zoomOut": "축소",
		"preview.viewport.zoomReset": "실제 크기 (100%)",
		"preview.viewport.zoomValue": "{percent}%",
		"project.actions.archive": "프로젝트 보관",
		"project.actions.create": "새 프로젝트",
		"project.actions.edit": "프로젝트 편집",
		"project.actions.editNameColor": "프로젝트 편집 (이름 및 색상)",
		"project.actions.unarchive": "프로젝트 보관 해제",
		"project.activityAt": "마지막 활동: {date}",
		"project.agentDefaults.allDefault": "모두 기본값",
		"project.agentDefaults.disabled": "비활성",
		"project.agentDefaults.disabledProvider": "{provider} (비활성)",
		"project.agentDefaults.everyFieldInherits": "모든 필드 상속",
		"project.agentDefaults.forceTo": "강제 지정:",
		"project.agentDefaults.globalDefaults": "전역 기본값",
		"project.agentDefaults.inheritedProvider": "상속됨: {provider}",
		"project.agentDefaults.loadFrom": "불러오기…",
		"project.agentDefaults.none": "없음",
		"project.agentDefaults.noSettings": "이 공급자에는 설정할 수 있는 에이전트 설정이 없습니다.",
		"project.agentDefaults.presetSource": "프리셋: {name}",
		"project.agentDefaults.projectSource": "프로젝트: {name}",
		"project.agentDefaults.providerHint": "이 프로젝트의 새 세션이 시작할 에이전트입니다. 상위 프로젝트에서 상속하며, 없으면 전역 기본값을 사용합니다.",
		"project.agentDefaults.providerLabel": "기본 공급자",
		"project.agentDefaults.resetToInherit": "모두 상속으로 초기화",
		"project.agentDefaults.settingsHint": "여기서 새 세션에 적용할 공급자별 기본값입니다. 비어 있는 필드는 상위 프로젝트에서 상속하며, 없으면 전역 기본값을 사용합니다.",
		"project.agentDefaults.settingsLabel": "에이전트 설정 기본값",
		"project.card.actionsTooltip": "프로젝트 작업",
		"project.card.activityTooltip": "프로젝트 활동 (주당 메시지 턴 수)",
		"project.card.costTooltip": "프로젝트 총비용",
		"project.card.menuLabel": "프로젝트 메뉴",
		"project.card.newSession": "새 세션",
		"project.card.newSessionTooltip": "이 프로젝트에서 새 세션 시작",
		"project.card.sessionCountTooltip": "세션 수",
		"project.edit.agentSettingsTab": "에이전트 설정",
		"project.edit.browserUrls.hint": "세션 브라우저 탭에 저장되는 URL이며, 선택한 URL이 홈 기본값입니다. 목록이 비어 있으면 상속합니다. 워크트리의 경우 상위 프로젝트의 URL, 그다음 상위 워크스페이스의 URL을 사용합니다.",
		"project.edit.dialogTitle": "프로젝트 편집",
		"project.edit.directory.create": "디렉터리 만들기",
		"project.edit.directory.createConfirmation": "{path} 디렉터리가 없습니다. 만들겠습니까?",
		"project.edit.directory.hint": "프로젝트 디렉터리의 절대 경로",
		"project.edit.directory.label": "디렉터리",
		"project.edit.directory.missing": "디스크에 디렉터리가 없습니다",
		"project.edit.directory.recheckFailed": "디스크에서 디렉터리를 찾을 수 없습니다 — 다시 확인에 실패했습니다",
		"project.edit.directory.stillMissing": "여전히 디스크에서 찾을 수 없습니다",
		"project.edit.errors.createFailed": "프로젝트를 만들지 못했습니다",
		"project.edit.errors.directoryNotAbsolute": "디렉터리 경로는 절대 경로여야 합니다(/로 시작).",
		"project.edit.errors.directoryRequired": "디렉터리 경로가 필요합니다",
		"project.edit.errors.duplicateName": "같은 이름의 프로젝트가 이미 있습니다",
		"project.edit.errors.nameTooLong": "이름은 25자 이하여야 합니다",
		"project.edit.errors.network": "네트워크 오류입니다. 다시 시도해 주세요.",
		"project.edit.errors.saveFailed": "프로젝트를 저장하지 못했습니다",
		"project.edit.icon.chooseFromScan": "이 프로젝트에 사용할 아이콘을 고르세요:",
		"project.edit.icon.chooseImage": "아이콘 설정…",
		"project.edit.icon.errors.readFailed": "파일을 읽지 못했습니다.",
		"project.edit.icon.errors.saveNetwork": "아이콘을 저장하는 중 네트워크 오류가 발생했습니다.",
		"project.edit.icon.errors.scanFailed": "스캔에 실패했습니다.",
		"project.edit.icon.errors.tooLarge": "이미지가 너무 큽니다(최대 5MB).",
		"project.edit.icon.errors.updateFailed": "아이콘을 업데이트하지 못했습니다.",
		"project.edit.icon.helpDescription": "Git 저장소에서 찾은 favicon 또는 로고를 자동으로 사용합니다. 이 프로젝트에 직접 아이콘을 설정할 수 있으며, 하위 프로젝트가 자체 아이콘을 설정하지 않는 한 하위 프로젝트에도 적용됩니다. “저장소 스캔…”은 찾은 모든 아이콘을 나열하므로 그중 하나를 고를 수 있습니다. “상속된 아이콘 따르기”는 이 프로젝트의 아이콘을 없애고 다시 상속합니다. “대신 색상 사용”은 색상 점을 표시합니다.",
		"project.edit.icon.helpTitle": "프로젝트 아이콘 정보",
		"project.edit.icon.inherit": "상속된 아이콘 따르기",
		"project.edit.icon.label": "아이콘",
		"project.edit.icon.scanDirectory": "디렉터리 스캔…",
		"project.edit.icon.scanEmpty": "이 저장소에서 아이콘을 찾지 못했습니다.",
		"project.edit.icon.scanEmptyDirectory": "이 디렉터리에서 아이콘을 찾지 못했습니다.",
		"project.edit.icon.scanRepository": "저장소 스캔…",
		"project.edit.icon.useColor": "대신 색상 사용",
		"project.edit.layout.hint": "이 프로젝트에서 새 세션이 열릴 때의 레이아웃입니다. 상속 = 워크트리인 경우 상위 프로젝트의 기본값을, 그다음으로 전역 기본값을 사용합니다.",
		"project.edit.name.hint": "선택 사항인 표시 이름입니다(최대 25자). 이름이 있는 프로젝트는 항상 이름이 없는 프로젝트보다 위에 표시됩니다.",
		"project.edit.name.placeholder": "프로젝트 이름",
		"project.edit.name.remove": "이름 제거",
		"project.edit.workspaces.addedCount": "{count}개 워크스페이스를 추가했습니다",
		"project.edit.workspaces.addMatching": "일치하는 워크스페이스 추가",
		"project.edit.workspaces.addPlaceholder": "워크스페이스에 추가...",
		"project.edit.workspaces.allArchived": "이 프로젝트의 워크스페이스가 모두 보관(숨김)되어 있습니다.",
		"project.edit.workspaces.autoAddHint": "자동 추가 패턴이 이 디렉터리와 일치하는 워크스페이스는 여기서 제거해도 프로젝트를 만들 때 자동으로 추가됩니다.",
		"project.edit.workspaces.directoryRequired": "디렉터리를 먼저 입력하세요",
		"project.edit.workspaces.noMatches": "일치하는 워크스페이스가 없습니다",
		"project.edit.workspaces.noneAssigned": "어떤 워크스페이스에도 속해 있지 않습니다.",
		"project.edit.workspaces.noneSelected": "선택한 워크스페이스가 없습니다.",
		"project.edit.workspaces.remove": "워크스페이스에서 제거",
		"project.edit.worktreeDirectory.hint": "이 프로젝트의 새 Git 워크트리를 만들 절대 기준 디렉터리입니다. 비워 두면 전역 기본값을 사용합니다.",
		"project.edit.worktreeDirectory.label": "워크트리 디렉터리",
		"project.edit.worktreeDirectory.useDefault": "{directory} 사용",
		"project.fileRoots.common": "공용 디렉터리",
		"project.fileRoots.home": "홈 디렉터리",
		"project.fileRoots.system": "시스템 루트",
		"project.list.empty": "프로젝트가 없습니다",
		"project.list.namedSection": "이름 있는 프로젝트",
		"project.list.namingHint": "프로젝트에 이름을 지정하면 목록 맨 위에 유지됩니다. 이름 있는 프로젝트는 항상 먼저 표시되어 중요한 프로젝트를 더 쉽게 찾을 수 있습니다. 이름을 지정하려면 아래 프로젝트에서 {menuIcon} 메뉴를 클릭하세요.",
		"project.list.otherSection": "기타 프로젝트",
		"project.missingDirectory.description": "이 프로젝트의 디렉터리가 더 이상 디스크에 없어 세션을 시작할 수 없습니다. 폴더를 복원한 뒤 다시 확인하세요. TwiCC는 폴더가 돌아온 것을 스스로 감지하지 않습니다.",
		"project.missingDirectory.recheckFailed": "다시 확인에 실패했습니다. 다시 시도해 주세요.",
		"project.missingDirectory.stillMissing": "여전히 디스크에서 찾을 수 없습니다.",
		"project.missingDirectory.title": "디렉터리를 찾을 수 없음",
		"project.missingDirectory.tooltip": "디스크에서 디렉터리를 찾을 수 없습니다. TwiCC는 마지막 확인 시점에 이 상태를 기록했으며, 복원된 폴더를 실시간으로 감지하지 않습니다.",
		"project.picker.workspaceProjects": "{workspace} 프로젝트",
		"project.projectless.session": "프로젝트 없는 세션",
		"project.projectless.sessions": "프로젝트 없는 세션",
		"project.roots.directory": "디렉터리",
		"project.roots.git": "Git 루트",
		"project.roots.mainDirectory": "메인 저장소 디렉터리",
		"project.roots.mainDirectoryGit": "메인 저장소 디렉터리 (Git 루트)",
		"project.roots.mainGit": "메인 저장소 Git 루트",
		"project.roots.projectDirectory": "프로젝트 디렉터리",
		"project.roots.projectDirectoryGit": "프로젝트 디렉터리 (Git 루트)",
		"project.roots.projectGit": "프로젝트 Git 루트",
		"project.roots.sessionFolder": "세션 폴더",
		"project.roots.sessionGit": "세션 Git 루트",
		"project.roots.working": "작업 디렉터리",
		"project.scope.all": "모든 프로젝트",
		"project.scope.workspace": "워크스페이스",
		"project.selector.allProjects": "모든 프로젝트",
		"project.selector.manageWorkspaces": "워크스페이스 관리...",
		"project.sessions.actions": "새 세션 작업",
		"project.sessions.archivedToast": "세션 {count}개를 보관했습니다.",
		"project.sessions.chooseAnotherProject": "다른 프로젝트 선택",
		"project.sessions.chooseDifferentProject": "다른 프로젝트 고르기",
		"project.sessions.create": "새 세션 만들기",
		"project.sessions.createInProject": "이 프로젝트에 새 세션 만들기",
		"project.sessions.loadFailed": "세션을 불러오지 못했습니다",
		"project.sessions.loading": "불러오는 중...",
		"project.sessions.missingDirectory": "이 프로젝트의 디렉터리가 없습니다 — 자세히 보려면 클릭하세요",
		"project.sessions.sessionLabel": "세션",
		"project.stats.overallActivity": "전체 활동량(주당 메시지 턴)",
		"project.stats.totalCost": "총 비용",
		"project.status.archived": "보관된 프로젝트",
		"project.tabs.files": "파일",
		"project.tabs.git": "Git",
		"project.tabs.stats": "통계",
		"project.tabs.terminal": "터미널",
		"project.tabs.timeline": "타임라인",
		"project.tree.collapseAll": "모두 접기",
		"project.tree.collapseFolder": "폴더 접기",
		"project.tree.expandAll": "모두 펼치기",
		"project.tree.expandFolder": "폴더 펼치기",
		"project.tree.projectCount": "프로젝트 {count}개",
		"project.trust.accept": "신뢰",
		"project.trust.applyToDescendants": "하위 폴더와 워크트리에 적용",
		"project.trust.decline": "신뢰 안 함",
		"project.trust.descendantsHint": "다른 결정을 내릴 때까지 하위 항목이 이 결정을 상속합니다.",
		"project.trust.description": "이 프로젝트를 신뢰합니까(내 코드, 잘 알려진 오픈 소스 프로젝트 또는 팀 작업)? 신뢰하면 Claude Code와 Codex가 이 프로젝트의 설정, 훅, MCP 서버, 프로젝트 명령과 에이전트를 불러옵니다. 신뢰하지 않으면 이 설정을 무시하고, 안전장치가 없는 모드(“권한 우회”, YOLO)를 차단합니다.",
		"project.trust.dialogTitle": "이 프로젝트를 신뢰할까요?",
		"project.trust.inherited": "상속됨: {status}",
		"project.trust.inheritedFrom": "상속됨: {status} ({source}에서)",
		"project.trust.inheritHint": "자체 결정이 없어 상위 프로젝트의 신뢰를 상속합니다.",
		"project.trust.label": "신뢰",
		"project.trust.options.trusted": "신뢰함",
		"project.trust.options.untrusted": "신뢰하지 않음",
		"project.trust.recheck": "다시 확인",
		"project.trust.resolved.trusted": "신뢰함",
		"project.trust.resolved.untrusted": "신뢰하지 않음",
		"project.trust.unresolvedHint": "결정되지 않았습니다. 여기서 세션을 시작할 때 물어봅니다.",
		"project.trust.untrustedLabel": "신뢰하지 않는 프로젝트",
		"project.trust.untrustedTooltip": "이 프로젝트는 신뢰하지 않습니다",
		"project.worktrees.absolutePathRequired": "경로는 절대 경로여야 합니다",
		"project.worktrees.appendBranch": "브랜치 이름 추가 (\"{branch}\")",
		"project.worktrees.branchHint": "기존 브랜치는 워크트리로 체크아웃되고, 모르는 이름은 새 브랜치를 만듭니다.",
		"project.worktrees.branchInUse": "사용 중",
		"project.worktrees.branchLabel": "새 브랜치 또는 기존 브랜치",
		"project.worktrees.branchRequired": "브랜치가 필요합니다",
		"project.worktrees.checkFailed": "이 폴더에서 Git 저장소를 확인하지 못했습니다.",
		"project.worktrees.count": "워크트리 ({count})",
		"project.worktrees.create": "워크트리 만들기",
		"project.worktrees.moveCreate": "대상 워크트리 만들기",
		"project.worktrees.createFailed": "워크트리를 만들지 못했습니다",
		"project.worktrees.currentHead": "현재 HEAD",
		"project.worktrees.description": "새 워크트리를 만들거나 기존 워크트리를 엽니다",
		"project.worktrees.moveDescription": "이동 대상으로 사용할 워크트리를 만들거나 고릅니다.",
		"project.worktrees.detachedTag": "detached",
		"project.worktrees.existingHint": "디스크에 이미 있는 이 저장소의 워크트리에서 세션을 엽니다.",
		"project.worktrees.moveExistingHint": "이 세션에 사용할 기존 워크트리를 고르세요.",
		"project.worktrees.existingTab": "기존 워크트리",
		"project.worktrees.gitFound": "Git 저장소를 찾았습니다.",
		"project.worktrees.gitNotFound": "이 폴더에서 Git 저장소를 찾지 못했습니다.",
		"project.worktrees.label": "워크트리",
		"project.worktrees.loadFailed": "워크트리를 불러오지 못했습니다.",
		"project.worktrees.loading": "워크트리를 불러오는 중…",
		"project.worktrees.networkError": "네트워크 오류입니다. 다시 시도해 주세요.",
		"project.worktrees.moveAction": "워크트리 만들기",
		"project.worktrees.moveActionKeys": "오른쪽 화살표를 누르면 '워크트리 만들기'로 초점이 이동합니다. 왼쪽 화살표를 누르면 프로젝트로 돌아갑니다.",
		"project.worktrees.newSession": "워크트리에서 새 세션",
		"project.worktrees.newTab": "새 워크트리",
		"project.worktrees.noDefaultHint": "기본 워크트리 디렉터리가 설정되어 있지 않습니다. 프로젝트별(프로젝트 편집 → 워크트리 디렉터리) 또는 전역(설정 → 기본 워크트리 디렉터리)으로 설정하면 이 경로가 미리 채워지고 브랜치 이름이 자동으로 추가됩니다.",
		"project.worktrees.noExisting": "아직 다른 워크트리가 없습니다. “새 워크트리” 탭에서 만들 수 있습니다.",
		"project.worktrees.moveEmpty": "이동 대상으로 사용할 수 있는 워크트리가 없습니다.",
		"project.worktrees.notGit": "Git 저장소가 아닙니다",
		"project.worktrees.notGitRecheck": "Git 저장소가 아닙니다 — 다시 확인(git init 후 등)",
		"project.worktrees.openFailed": "워크트리를 열지 못했습니다",
		"project.worktrees.openSession": "세션 열기",
		"project.worktrees.moveSelect": "이 워크트리 사용",
		"project.worktrees.pathExample": "예: {path}",
		"project.worktrees.pathHint": "워크트리를 만들 절대 경로",
		"project.worktrees.pathLabel": "경로",
		"project.worktrees.selectPlaceholder": "워크트리 선택…",
		"project.worktrees.startFrom": "시작 지점",
		"project.worktrees.startFromHint": "새 브랜치는 이 ref에서 시작합니다",
		"project.worktrees.title": "워크트리",
		"project.worktrees.unavailableTag": "사용할 수 없음",
		"providers.activation.defaultHint": "새 세션을 만들 때 언제든 다른 공급자를 고를 수 있습니다.",
		"providers.activation.defaultPlaceholder": "기본 공급자 선택…",
		"providers.activation.intro": "TwiCC는 여러 AI 코딩 공급자를 지원합니다. 사용할 공급자를 선택하고 새 세션의 기본값을 고르세요. {settings}에서 언제든 변경할 수 있습니다.",
		"providers.activation.settingsPath": "설정 → 공급자",
		"providers.activation.title": "공급자 선택",
		"providers.auth.checkAgain": "다시 확인",
		"providers.auth.commandCopied": "명령을 클립보드에 복사했습니다",
		"providers.auth.copyCommand": "클릭하여 복사",
		"providers.auth.disable": "공급자 비활성화",
		"providers.auth.disabledToast": "{provider} 공급자를 비활성화했습니다",
		"providers.auth.launchInTerminal": "터미널에서 실행",
		"providers.auth.runCommand": "메시지를 보내려면 {command} 명령을 실행하세요.",
		"providers.auth.unauthenticatedTitle": "{provider} CLI가 인증되지 않았습니다",
		"search.global.allProjects": "모든 프로젝트",
		"search.global.anyOld": "오래된 전체",
		"search.global.anyRecent": "최근 전체",
		"search.global.anySource": "모든 소스",
		"search.global.errors.failed": "검색 오류입니다. 다시 시도해 주세요",
		"search.global.errors.indexBuilding": "검색 색인을 아직 만들고 있습니다…",
		"search.global.errors.invalidQuery": "잘못된 검색어입니다",
		"search.global.errors.network": "네트워크 오류입니다. 다시 시도해 주세요",
		"search.global.indexing": "색인 생성 중({percent}%) — 결과가 불완전할 수 있습니다",
		"search.global.loadMore": "결과 더 불러오기",
		"search.global.minimumCharacters": "검색하려면 2자 이상 입력하세요",
		"search.global.moreMatches": "일치 항목 {count}개 더",
		"search.global.newerThan.days": "{count}일 이내",
		"search.global.newerThan.hours": "{count}시간 이내",
		"search.global.newerThan.months": "{count}개월 이내",
		"search.global.noResults": "결과가 없습니다",
		"search.global.olderThan.days": "{count}일 이전",
		"search.global.olderThan.hours": "{count}시간 이전",
		"search.global.olderThan.months": "{count}개월 이전",
		"search.global.partialMatches": "모든 검색어를 한 메시지에 담은 세션이 없습니다. 하나 이상 일치하는 세션을 관련도 높은 순서로 표시합니다.",
		"search.global.placeholder": "모든 세션에서 검색...",
		"search.global.searching": "검색 중…",
		"search.global.sources.assistant": "어시스턴트",
		"search.global.sources.title": "제목",
		"search.global.sources.user": "사용자",
		"search.global.workspaceProjects": "{workspace} 프로젝트",
		"session.actions.archiveStopsProvider": "세션 보관({provider} 프로세스가 정지됩니다)",
		"session.actions.archiveStopsShells": "세션 보관({provider} 프로세스가 정지되고 백그라운드 셸 {count}개가 강제 종료됩니다)",
		"session.actions.archiveTooltip": "세션 보관",
		"session.actions.create": "새 세션",
		"session.actions.deleteDraft": "초안 삭제",
		"session.actions.markRead": "읽음으로 표시",
		"session.actions.markUnread": "읽지 않음으로 표시",
		"session.actions.renameDisabledTooltip": "이름을 변경할 수 없습니다: 공급자가 비활성화되어 있습니다.",
		"session.actions.renameTooltip": "세션 이름 변경",
		"session.actions.unarchiveTooltip": "세션 보관 해제",
		"session.activity.activeCount": "활성 세션 {count}개",
		"session.activity.pendingCount": "대기 중인 요청 {count}개",
		"session.activity.unreadCount": "읽지 않은 세션 {count}개",
		"session.agent.fallbackName": "에이전트 \"{name}\"",
		"session.agentSettings.benchmark.autoSelect": "최적 자동 선택",
		"session.agentSettings.benchmark.cost": "비용",
		"session.agentSettings.benchmark.defaultProviderOnly": "기본 공급자만",
		"session.agentSettings.benchmark.difficulty": "작업 난이도",
		"session.agentSettings.benchmark.favor": "선호",
		"session.agentSettings.benchmark.speed": "속도",
		"session.agentSettings.benchmark.taskType": "작업 유형",
		"session.agentSettings.contextWindow": "{size} 컨텍스트",
		"session.agentSettings.details.hide": "세부 정보 숨기기",
		"session.agentSettings.details.showOnHover": "마우스를 올리면 세부 정보 표시",
		"session.agentSettings.globalDefaults": "전역 기본값",
		"session.agentSettings.matrix.benchmarkTitle": "{model} × {effort} 벤치마크 데이터",
		"session.agentSettings.matrix.cellScore": "{provider} · {model} · {effort} · 점수 {score}",
		"session.agentSettings.matrix.cellUnavailable": "{provider} · {model} · {effort} · 사용할 수 없음",
		"session.agentSettings.matrix.cellUnknownScore": "{provider} · {model} · {effort} · 점수 알 수 없음",
		"session.agentSettings.matrix.default": "기본",
		"session.agentSettings.matrix.hideOlder": "이전 모델 숨기기",
		"session.agentSettings.matrix.noData": "Artificial Analysis는 이 모델 × 추론 강도 조합에 대해 쓸 만한 데이터를 제공하지 않습니다.",
		"session.agentSettings.matrix.numbersHelp": "이 숫자들에 대한 자세한 설명은 매트릭스 위의 “이 숫자들은 무엇인가요?”를 참고하세요.",
		"session.agentSettings.matrix.selected": "선택됨",
		"session.agentSettings.matrix.showOlder": "이전 모델 표시",
		"session.agentSettings.picker.effort": "추론 강도",
		"session.agentSettings.picker.matrix": "점수 매트릭스 표시",
		"session.agentSettings.picker.modelOrder": "모델, 약한 것부터 강한 것 순",
		"session.agentSettings.picker.numbersHelp": "이 숫자들은 무엇인가요?",
		"session.agentSettings.picker.provider": "공급자",
		"session.agentSettings.picker.simple": "간단한 선택기 표시",
		"session.agentSettings.popover.applyHint": "변경 사항을 적용하려면 \"{button}\"을 클릭하세요.",
		"session.agentSettings.popover.defaultValue": "기본값: {value}",
		"session.agentSettings.popover.discard": "저장하지 않은 변경 사항 버리기",
		"session.agentSettings.popover.forceTo": "강제 지정:",
		"session.agentSettings.popover.managePresets": "프리셋 관리",
		"session.agentSettings.popover.pending": "변경 사항을 저장했습니다. 대기 중인 요청에 응답하면 적용됩니다.",
		"session.agentSettings.popover.picker": "모델 및 추론 강도 선택기",
		"session.agentSettings.popover.presets": "초기화 / 프리셋",
		"session.agentSettings.popover.resetValue": "기본값으로 초기화: {value}",
		"session.agentSettings.presetCopy": "{name} (사본)",
		"session.agentSettings.projectDefault": "프로젝트 기본값",
		"session.agentSettings.worktreeDefault": "워크트리 기본값",
		"session.anchoredMessage.showMore": "더 보기",
		"session.anchoredMessage.showLess": "접기",
		"session.apiError.message": "{provider} 오류: {message}",
		"session.apiError.resend": "메시지 다시 보내기",
		"session.apiError.retryAttempt": "재시도 {attempt}/{max}",
		"session.apiError.status": "상태: {status}",
		"session.apiError.unknown": "알 수 없는 오류",
		"session.autoResume.scheduled": "{time}쯤 자동 재개 (시도 {attempt})",
		"session.autoResume.inFlight": "자동 재개 진행 중",
		"session.autoResume.cancel": "취소",
		"session.autoResume.cancelError": "자동 재개를 취소하지 못했습니다",
		"session.approval.addAllowRule": "허용 규칙 추가",
		"session.approval.addAllowRuleHint": "승인하고 이 명령을 영구 허용 목록에 추가합니다.",
		"session.approval.additionalPermissions": "추가 권한을 요청합니다",
		"session.approval.allowNetwork": "네트워크 접근 허용",
		"session.approval.allowNetworkHint": "승인하고 네트워크 정책 변경을 영구 적용합니다.",
		"session.approval.always": "항상",
		"session.approval.applyPermission": "이 권한 적용",
		"session.approval.approve": "승인",
		"session.approval.approveChanges": "변경 내용과 함께 승인",
		"session.approval.approveChangesTooltip": "편집한 도구 입력으로 승인합니다.",
		"session.approval.approveHint": "이 작업을 승인합니다.",
		"session.approval.approveTooltip": "그대로 승인합니다.",
		"session.approval.cancelTurn": "턴 취소",
		"session.approval.cancelTurnHint": "이 턴을 끝냅니다. Codex가 제어권을 사용자에게 돌려줍니다. 에이전트를 강제 종료하는 정지와 다릅니다.",
		"session.approval.deny": "거부",
		"session.approval.denyHint": "이 작업을 거절합니다. Codex가 다른 방법을 시도할 수 있습니다.",
		"session.approval.denyPlaceholder": "거부 사유(선택 사항)",
		"session.approval.denyTooltip": "이 작업을 거절합니다. Claude가 메시지를 받게 됩니다.",
		"session.approval.fileChange.add": "추가",
		"session.approval.fileChange.delete": "삭제",
		"session.approval.fileChange.update": "업데이트",
		"session.approval.forSession": "이 세션에",
		"session.approval.forTurn": "이 턴에",
		"session.approval.keepMode": "변경 안 함",
		"session.approval.keepModeCurrent": "변경 안 함(현재: {mode})",
		"session.approval.mcpAlwaysHint": "승인하고 이 도구는 다시 묻지 않습니다.",
		"session.approval.mcpApproveHint": "이 도구 호출을 승인합니다.",
		"session.approval.mcpDenyHint": "이 도구 호출을 거절합니다. Codex가 다른 방법을 시도할 수 있습니다.",
		"session.approval.mcpOnceHint": "이번 호출만 승인합니다.",
		"session.approval.mcpSessionHint": "승인하고 세션이 끝날 때까지 기억합니다.",
		"session.approval.mcpToolCall": "MCP 도구 호출",
		"session.approval.missingTool": "알 수 없는 도구",
		"session.approval.modes.acceptEdits": "모든 편집 수락",
		"session.approval.modes.auto": "자동",
		"session.approval.modes.bypassPermissions": "권한 우회",
		"session.approval.modes.default": "기본",
		"session.approval.modes.dontAsk": "묻지 않음",
		"session.approval.modes.plan": "계획",
		"session.approval.modifyFiles": "{provider}에서 파일 {count}개를 수정하려고 합니다",
		"session.approval.moreOptions": "승인 옵션 더 보기",
		"session.approval.moreOptionsHint": "승인 옵션이 더 있습니다.",
		"session.approval.networkAccess": "{protocol} 경로로 {host}에 네트워크 접근을 요청합니다",
		"session.approval.noQuery": "(검색어 없음)",
		"session.approval.once": "한 번",
		"session.approval.onceHint": "이번 작업만 승인합니다.",
		"session.approval.permissionMode": "권한 모드",
		"session.approval.permissionsSessionHint": "요청된 권한을 세션 전체에 부여합니다.",
		"session.approval.permissionsTurnHint": "요청된 권한을 현재 턴에만 부여합니다.",
		"session.approval.runCommand": "{provider}에서 명령을 실행하려고 합니다",
		"session.approval.searchInPath": "{path}에서 {query} 검색",
		"session.approval.sessionHint": "승인하고 세션이 끝날 때까지 이 결정을 기억합니다.",
		"session.approval.suggestions": "권한 제안 {count}개",
		"session.approval.suggestionsAccepted": "권한 제안 {count}개({accepted}개 승인됨)",
		"session.approval.suggestionsAllAccepted": "권한 제안 {count}개(모두 승인됨)",
		"session.approval.switchMode": "{mode} 모드로 전환",
		"session.approval.switchModeUnavailable": "{mode} 모드로 전환(사용 불가)",
		"session.approval.unknownProtocol": "알 수 없음",
		"session.approval.unknownServer": "알 수 없는 서버",
		"session.approval.unknownTool": "알 수 없는 tool_name: {tool}",
		"session.approval.untrustedMode": "신뢰하지 않는 프로젝트에서는 사용할 수 없습니다.",
		"session.archiveDescendants.archiveOnly": "이 세션만 보관",
		"session.archiveDescendants.archiveWith": "하위 세션 {count}개와 함께 보관",
		"session.archiveDescendants.cancel": "취소",
		"session.archiveDescendants.deselectAll": "모두 선택 해제",
		"session.archiveDescendants.failed": "세션 {count}개를 보관하지 못했습니다.",
		"session.archiveDescendants.intro": "함께 보관할 하위 세션을 선택하세요:",
		"session.archiveDescendants.loadError": "하위 세션을 불러오지 못했습니다.",
		"session.archiveDescendants.loading": "하위 세션을 불러오는 중…",
		"session.archiveDescendants.selectAll": "모두 선택",
		"session.archiveDescendants.stopArchiveOnly": "정지하고 이 세션만 보관",
		"session.archiveDescendants.stopArchiveWith": "정지하고 하위 세션 {count}개와 함께 보관",
		"session.archiveDescendants.title": "\"{title}\" 세션을 보관할까요?",
		"session.artifacts.rootLabel": "세션 아티팩트",
		"session.autoReview.actions.applyPatch": "파일 변경",
		"session.autoReview.actions.command": "명령",
		"session.autoReview.actions.execve": "프로그램 실행",
		"session.autoReview.actions.fallback": "동작",
		"session.autoReview.actions.mcpToolCall": "MCP 도구 호출",
		"session.autoReview.actions.networkAccess": "네트워크 접근",
		"session.autoReview.actions.requestPermissions": "추가 권한",
		"session.autoReview.approveRetry": "승인하고 다시 시도",
		"session.autoReview.approveRetryHint": "이 동작을 그대로 승인하고 Codex에 다시 시도를 요청합니다.",
		"session.autoReview.denied": "자동 검토에서 이 동작을 거부했습니다",
		"session.autoReview.keepDenied": "거부 유지",
		"session.autoReview.keepDeniedHint": "자동 검토의 결정을 유지합니다. Codex가 다른 방법을 사용할 수 있습니다.",
		"session.autoReview.port": "포트 {port}",
		"session.autoReview.protocolPort": "{protocol} · 포트 {port}",
		"session.autoReview.risk": "위험도 {level}",
		"session.autoReview.riskLevels.critical": "심각",
		"session.autoReview.riskLevels.high": "높음",
		"session.autoReview.riskLevels.low": "낮음",
		"session.autoReview.riskLevels.medium": "보통",
		"session.autoReview.target": "대상",
		"session.background.aggregateSuffix": " ({items})",
		"session.background.archiveKill": "{action} ({provider} 프로세스를 정지하고 백그라운드 셸 {count}개를 강제 종료합니다)",
		"session.background.archiveStop": "{action} ({provider} 프로세스를 정지합니다)",
		"session.background.cancelCrons": "활성 cron 작업 {count}개가 취소됩니다.",
		"session.background.cronCount": "활성 cron 작업 {count}개",
		"session.background.cronNextRun": "활성 cron 작업 {count}개 — 다음 실행 {time}",
		"session.background.cronsLost": "활성 cron 작업이 사라집니다",
		"session.background.deferred": "이 설정에 필요한 재시작은 백그라운드 셸 {count}개가 끝나거나 {label} 프로세스를 정지하면 진행됩니다.",
		"session.background.deferredSending": "이 설정에 필요한 재시작은 백그라운드 셸 {count}개가 끝나거나 {label} 프로세스를 정지하면 진행됩니다. 메시지는 재시작 전에 지금 전송됩니다.",
		"session.background.deferredWorking": "이 설정에 필요한 재시작은 {label}의 현재 작업이 끝나고 백그라운드 셸 {count}개가 끝난 뒤에, 또는 {label} 프로세스를 정지하면 진행됩니다.",
		"session.background.deferredWorkingSending": "이 설정에 필요한 재시작은 {label}의 현재 작업이 끝나고 백그라운드 셸 {count}개가 끝난 뒤에, 또는 {label} 프로세스를 정지하면 진행됩니다. 메시지는 재시작 전에 지금 전송됩니다.",
		"session.background.idleShellsSuffix": ", 백그라운드 셸 {count}개 있음",
		"session.background.kill": "정지하면 백그라운드 셸 {count}개가 강제 종료됩니다.",
		"session.background.killShells": "백그라운드 셸 {count}개가 강제 종료됩니다.",
		"session.background.lost": "백그라운드 작업이 사라집니다",
		"session.background.monitorCount": "모니터 {count}개",
		"session.background.plainShellCount": "셸 {count}개",
		"session.background.shellCount": "백그라운드 셸 {count}개",
		"session.background.shellsKilled": "백그라운드 셸이 강제 종료됩니다",
		"session.background.shellsRunning": "백그라운드 셸 {count}개 실행 중",
		"session.background.shellsStillRunning": "백그라운드 셸 {count}개 아직 실행 중",
		"session.background.state": "{provider} 상태: {state}",
		"session.background.stateWithCrons": "{state} ({crons})",
		"session.background.stateWithShells": "{state} — {shells}",
		"session.background.stopProcesses": "실행 중인 프로세스 {count}개가 정지됩니다.",
		"session.background.subagentCount": "서브에이전트 {count}개",
		"session.background.workflowCount": "워크플로 {count}개",
		"session.background.workflowsRunning": "워크플로 {count}개 실행 중",
		"session.benchmarks.details.abilityDescription": "이 작업 유형에서의 역량(0–100).",
		"session.benchmarks.details.cost": "작업당 비용",
		"session.benchmarks.details.costDescription": "작업 하나의 평균 비용입니다.",
		"session.benchmarks.details.score": "점수",
		"session.benchmarks.details.scoreDescription": "이 작업에 대한 점수입니다. 100 = 최적 선택.",
		"session.benchmarks.details.target": "목표",
		"session.benchmarks.details.targetDescription": "작업 난이도에서 설정한 수준입니다.",
		"session.benchmarks.details.taskScore": "{task} 점수",
		"session.benchmarks.details.time": "작업당 시간",
		"session.benchmarks.details.timeDescription": "작업 하나의 평균 디코딩 시간입니다.",
		"session.benchmarks.taskTypes.automation": "자동화 및 도구",
		"session.benchmarks.taskTypes.coding": "코딩 및 터미널",
		"session.benchmarks.taskTypes.general": "일반(Intelligence Index)",
		"session.benchmarks.taskTypes.knowledge": "사실 지식",
		"session.benchmarks.taskTypes.office": "오피스 및 지식 작업",
		"session.benchmarks.taskTypes.science": "과학 및 추론",
		"session.bulkArchive.allProjects": "모든 프로젝트",
		"session.bulkArchive.archiveCount": "{count}개 보관",
		"session.bulkArchive.confirmCount": "세션 {count}개를 보관합니다.",
		"session.bulkArchive.counting": "계산 중…",
		"session.bulkArchive.empty": "이 범위에는 {duration}보다 오래된 보관 대상 세션이 없습니다.",
		"session.bulkArchive.errors.archive": "세션을 보관하지 못했습니다.",
		"session.bulkArchive.errors.count": "개수를 가져오지 못했습니다.",
		"session.bulkArchive.errors.unknownPreset": "알 수 없는 기간 프리셋: {preset}",
		"session.bulkArchive.exclusions": "고정된 세션과 활성 프로세스가 있는 세션은 제외됩니다.",
		"session.bulkArchive.includeArchived": "보관된 프로젝트의 세션 포함",
		"session.bulkArchive.matching": "일치:",
		"session.bulkArchive.olderThan": "다음보다 오래된 세션 보관",
		"session.bulkArchive.scope": "범위:",
		"session.bulkArchive.title": "세션 보관",
		"session.bulkArchive.workspaceProjects": "워크스페이스 프로젝트:",
		"session.chatNavigation.first": "첫 메시지로 이동",
		"session.chatNavigation.label": "대화 탐색",
		"session.chatNavigation.last": "마지막 메시지로 이동",
		"session.chatNavigation.next": "다음 메시지 블록",
		"session.chatNavigation.nextText": "다음 텍스트 블록",
		"session.chatNavigation.previous": "이전 메시지 블록",
		"session.chatNavigation.previousText": "이전 텍스트 블록",
		"session.commands.pin.everywhere": "모든 곳",
		"session.commands.pin.none": "고정 안 함",
		"session.commands.pin.project": "프로젝트",
		"session.commands.pin.workspace": "워크스페이스",
		"session.data.errors.bookmark": "아티팩트 북마크를 불러오지 못했습니다: {status}",
		"session.data.errors.createBookmark": "아티팩트 북마크를 만들지 못했습니다",
		"session.data.errors.deleteBookmark": "아티팩트 북마크를 삭제하지 못했습니다",
		"session.data.errors.dismissGoal": "목표를 닫지 못했습니다",
		"session.data.errors.events": "세션 이벤트 요청에 실패했습니다 ({status})",
		"session.data.errors.network": "네트워크에 연결할 수 없음",
		"session.data.errors.noData": "30초 동안 데이터를 받지 못했습니다",
		"session.data.errors.rename": "세션 이름을 변경하지 못했습니다",
		"session.data.errors.server": "서버 오류 ({status})",
		"session.data.errors.session": "세션을 불러오지 못했습니다: {status}",
		"session.data.errors.sessions": "세션 목록을 불러오지 못했습니다: {status}",
		"session.data.errors.structure": "세션 구조를 불러오지 못했습니다",
		"session.data.errors.unexpected": "예기치 않은 오류",
		"session.data.errors.updateBookmark": "아티팩트 북마크를 업데이트하지 못했습니다",
		"session.data.errors.updateProject": "프로젝트를 업데이트하지 못했습니다",
		"session.data.errors.updateSession": "세션을 업데이트하지 못했습니다",
		"session.debug.forceTooltip": "이 세션에만 디버그 보기 강제",
		"session.debug.label": "디버그",
		"session.debug.restoreGlobalTooltip": "이 세션에 디버그 보기를 강제했습니다 — 클릭하면 전역 모드로 복원합니다",
		"session.debug.viewLabel": "디버그 보기",
		"session.directory.copied": "디렉터리를 클립보드에 복사했습니다",
		"session.directory.cwd": "작업 디렉터리 (cwd) (클릭하여 복사)",
		"session.directory.gitWorktree": "Git 작업 디렉터리 (클릭하여 복사)",
		"session.directory.project": "프로젝트 디렉터리 (클릭하여 복사)",
		"session.directory.projectGitRoot": "프로젝트 Git 루트 (클릭하여 복사)",
		"session.directory.openTooltip": "파일 탐색기에서 열기",
		"session.drop.attachFailed": "파일을 첨부할 수 없습니다",
		"session.drop.files": "여기에 파일을 놓으세요",
		"session.drop.processFailed": "파일을 처리하지 못했습니다",
		"session.drop.sessionLink": "놓으면 이 세션에 대한 링크가 삽입됩니다",
		"session.drop.text": "메시지에 텍스트 놓기",
		"session.editor.phrases.all": "전체",
		"session.editor.phrases.byWord": "단어 단위",
		"session.editor.phrases.close": "닫기",
		"session.editor.phrases.completions": "자동 완성",
		"session.editor.phrases.controlCharacter": "제어 문자",
		"session.editor.phrases.currentMatch": "현재 일치",
		"session.editor.phrases.find": "찾기",
		"session.editor.phrases.foldedCode": "접힌 코드",
		"session.editor.phrases.foldedLines": "접힌 줄",
		"session.editor.phrases.foldLine": "줄 접기",
		"session.editor.phrases.go": "이동",
		"session.editor.phrases.goToLine": "줄로 이동",
		"session.editor.phrases.matchCase": "대/소문자 구분",
		"session.editor.phrases.next": "다음",
		"session.editor.phrases.onLine": "줄",
		"session.editor.phrases.previous": "이전",
		"session.editor.phrases.regexp": "정규식",
		"session.editor.phrases.replace": "바꾸기",
		"session.editor.phrases.replaceAll": "모두 바꾸기",
		"session.editor.phrases.replacedLine": "줄 $에서 일치 항목을 바꿨습니다",
		"session.editor.phrases.replacedMatches": "$개 일치 항목을 바꿨습니다",
		"session.editor.phrases.replaceInput": "바꾸기",
		"session.editor.phrases.selectionDeleted": "선택 영역을 삭제했습니다",
		"session.editor.phrases.to": "→",
		"session.editor.phrases.unfold": "펼치기",
		"session.editor.phrases.unfoldedLines": "펼친 줄",
		"session.editor.phrases.unfoldLine": "줄 펼치기",
		"session.elicitation.decline": "거절",
		"session.elicitation.form.cancelHint": "응답하지 않고 양식을 닫습니다.",
		"session.elicitation.form.declineHint": "이 정보 제공을 거절합니다.",
		"session.elicitation.form.submit": "제출",
		"session.elicitation.form.submitHint": "MCP 서버로 양식을 전송합니다.",
		"session.elicitation.form.title": "MCP 양식",
		"session.elicitation.form.unsupportedField": "\"{name}\"의 필드 유형은 지원하지 않습니다.",
		"session.elicitation.url.cancelHint": "응답하지 않고 닫습니다.",
		"session.elicitation.url.copied": "URL을 클립보드에 복사했습니다",
		"session.elicitation.url.copy": "클릭하여 복사",
		"session.elicitation.url.declineHint": "이 요청을 거절합니다.",
		"session.elicitation.url.done": "완료",
		"session.elicitation.url.doneHint": "열린 페이지에서 절차를 마쳤음을 확인합니다.",
		"session.elicitation.url.open": "링크 열기",
		"session.elicitation.url.openHint": "새 탭에서 이 URL을 엽니다.",
		"session.elicitation.url.title": "MCP URL 요청",
		"session.events.errors.pagination": "세션 이벤트 페이지네이션이 진행되지 않았습니다",
		"session.events.errors.timeout": "세션 이벤트 요청 시간이 초과되었습니다",
		"session.failedSend.attachmentsLost": "첨부 파일이 너무 커서 보존하지 못했습니다 — 텍스트만 다시 시도하거나 편집할 수 있습니다.",
		"session.failedSend.attachmentsOnlyLost": "첨부 파일이 너무 커서 보존하지 못했고, 텍스트도 없어서 다시 시도할 내용이 남아 있지 않습니다.",
		"session.failedSend.restoreFailed": "메시지를 복원하지 못했습니다. 메시지는 복구할 수 있도록 그대로 남아 있습니다.",
		"session.failedSend.retrySaveFailed": "다시 시도를 저장하지 못했습니다. 메시지는 복구할 수 있도록 그대로 남아 있습니다.",
		"session.git.branchCopied": "브랜치를 클립보드에 복사했습니다",
		"session.git.branchLabel": "Git 브랜치",
		"session.git.copyBranchTooltip": "Git 브랜치 (클릭하여 복사)",
		"session.goal.active": "활성",
		"session.goal.barTitle": "목표: {objective}",
		"session.goal.completed": "완료",
		"session.goal.dismiss": "이 목표 닫기",
		"session.goal.dismissError": "목표를 닫지 못했습니다",
		"session.goal.earlier": "이전 발언",
		"session.goal.earlierCount": "이전 발언 ({count})",
		"session.goal.maximize": "최대화",
		"session.goal.minimize": "최소화",
		"session.goal.notConnected": "연결되지 않았습니다 — 잠시 후 다시 시도해 주세요",
		"session.goal.previous": "이전 목표",
		"session.goal.restore": "복원",
		"session.goal.setDate": "{date}로 설정",
		"session.goal.setHint": "새 목표 설정 (/goal … 전송)",
		"session.goal.setPlaceholder": "새 목표 설정…",
		"session.goal.show": "목표 표시",
		"session.goal.states.blocked": "차단됨",
		"session.goal.states.budgetLimited": "예산 한도",
		"session.goal.states.paused": "일시 중지",
		"session.goal.states.usageLimited": "사용량 한도",
		"session.goal.stop": "목표 정지",
		"session.goal.stopHint": "목표 정지 (/goal clear 전송)",
		"session.goal.stopped": "정지됨",
		"session.goal.title": "목표",
		"session.goal.updatedDate": "{date}에 업데이트",
		"session.goal.updateHint": "목표 업데이트 (/goal … 전송)",
		"session.goal.updatePlaceholder": "목표 업데이트…",
		"session.header.parentSession": "상위 세션",
		"session.header.toggleDetails": "세부 정보 켜기/끄기",
		"session.header.moreActions": "추가 작업",
		"session.history.cannotContinue": "이 세션의 기록을 사용할 수 없어 TwiCC에서 이어갈 수 없습니다.",
		"session.history.cleanedUp": "세션 파일이 {provider}에서 정리되었습니다. 대화 기록은 참고용으로 보존되었습니다.",
		"session.history.contentLoadFailed": "세션 콘텐츠를 불러오지 못했습니다",
		"session.history.directoryBlocked": "다시 만들 수 없습니다: 경로가 파일로 사용 중이거나 접근할 수 없습니다.",
		"session.history.directoryGone": "이 세션은 재개할 수 없습니다: 작업 디렉터리가 더 이상 존재하지 않습니다.",
		"session.history.directoryRecreate": "세션을 재개하려면 디렉터리를 다시 만들기 (빈 상태)",
		"session.history.directoryRecreateFailed": "디렉터리를 다시 만들지 못했습니다.",
		"session.history.empty": "아직 표시할 내용이 없습니다",
		"session.history.enableProvider": "이 세션을 재개하려면 {settings}에서 {provider}를 다시 활성화하세요.",
		"session.history.eventsLoadFailed": "세션 이벤트를 불러오지 못했습니다",
		"session.history.migrationFailed": "Codex가 rollout을 현재 세션 형식으로 변환하지 못했습니다 ({reason}).",
		"session.history.preparing": "세션을 준비하는 중입니다. 잠시 기다려 주세요...",
		"session.history.preparingSlow": "준비가 예상보다 오래 걸리고 있습니다. 이 TwiCC 인스턴스 밖의 에이전트가 아직 이 세션을 업데이트하는 중일 수 있습니다. 세션이 안정되면 준비가 자동으로 다시 시작됩니다.",
		"session.history.providerDisabled": "{provider} 비활성화됨",
		"session.history.providersSettings": "설정 → 공급자",
		"session.history.readOnly": "읽기 전용 세션",
		"session.history.reason": "이유: {reason}.",
		"session.history.restartHint": "에이전트가 끝난 뒤에도 이 메시지가 남아 있으면 이 TwiCC 인스턴스를 다시 시작하세요.",
		"session.history.rolloutMissing": "Codex rollout 파일이 더 이상 디스크에 없습니다.",
		"session.history.slowNetwork": "네트워크가 느리거나 세션이 큽니다: 불러오는 데 시간이 걸릴 수 있습니다.",
		"session.history.unavailable": "이 세션의 기록을 사용할 수 없습니다.",
		"session.items.compacted": "세션을 압축했습니다",
		"session.items.compactSummaryMissing": "{provider}에서 컨텍스트 요약을 제공하지 않았습니다",
		"session.items.hideJson": "JSON 숨기기",
		"session.items.lineNumber": "줄 번호",
		"session.items.noData": "사용 가능한 데이터가 없습니다",
		"session.items.showConversation": "대화 표시",
		"session.items.showDetails": "세부 정보 표시",
		"session.items.showJson": "JSON 표시",
		"session.items.unhandledEvent": "처리되지 않은 이벤트",
		"session.layout.closeOverlay": "오버레이 닫기",
		"session.layout.doubleClickMaximize": "두 번 클릭하여 최대화",
		"session.layout.doubleClickRestore": "두 번 클릭하여 복원",
		"session.layout.errors.defaultsFailed": "모든 기본값을 설정하지 못했습니다. 다시 시도해 주세요.",
		"session.layout.errors.duplicateName": "\"{name}\" 이름의 레이아웃이 이미 있습니다.",
		"session.layout.errors.emptyName": "이름은 비워 둘 수 없습니다.",
		"session.layout.errors.missing": "해당 레이아웃이 더 이상 존재하지 않습니다.",
		"session.layout.errors.reassignFailed": "모든 프로젝트를 다시 배정하지 못했습니다. 다시 시도하십시오.",
		"session.layout.errors.saveFailed": "레이아웃을 저장하지 못했습니다.",
		"session.layout.gutter.closeOverlay": "{tab} — 오버레이 닫기",
		"session.layout.gutter.morecloseOverlay": "그 외 {count}개: {tabs} — 오버레이 닫기",
		"session.layout.gutter.morepeekOverlay": "그 외 {count}개: {tabs} — 오버레이 살펴보기",
		"session.layout.gutter.morerestore": "그 외 {count}개: {tabs} — 복원",
		"session.layout.gutter.moreshowColumn": "그 외 {count}개: {tabs} — 이 열 표시",
		"session.layout.gutter.open": "클릭하여 열기",
		"session.layout.gutter.openMaximize": "클릭하여 열기 · 더블클릭하여 최대화",
		"session.layout.gutter.peekOverlay": "{tab} — 오버레이 살펴보기",
		"session.layout.gutter.restore": "{tab} — 복원",
		"session.layout.gutter.restoreMaximize": "{tab} — 복원 · 더블클릭하여 최대화",
		"session.layout.gutter.showColumn": "{tab} — 이 열 표시",
		"session.layout.gutter.showColumnMaximize": "{tab} — 이 열 표시 · 더블클릭하여 최대화",
		"session.layout.label": "레이아웃",
		"session.layout.manage.cancelDelete": "삭제 취소",
		"session.layout.manage.cancelRename": "이름 변경 취소",
		"session.layout.manage.confirmDelete": "삭제 확인",
		"session.layout.manage.deleteConfirm": "삭제할까요?",
		"session.layout.manage.empty": "저장된 레이아웃이 아직 없습니다. 세션에서 패널을 몇 개 도킹한 뒤 레이아웃 메뉴의\n                “레이아웃 저장”으로 만들어 보십시오.",
		"session.layout.manage.inheritOption": "자동 (상위 범위에서 상속)",
		"session.layout.manage.reassignGlobal": "전역 기본값에서 사용 중입니다. 다시 배정할 대상:",
		"session.layout.manage.reassignGlobalProjects": "전역 기본값과 프로젝트 {count}개에서 사용 중입니다. 다시 배정할 대상:",
		"session.layout.manage.reassignProjects": "프로젝트 {count}개에서 사용 중입니다. 다시 배정할 대상:",
		"session.layout.manage.saveName": "저장 이름",
		"session.layout.manage.title": "레이아웃 관리",
		"session.layout.maximize": "최대화",
		"session.layout.maximizeMain": "메인 영역 최대화",
		"session.layout.maximizeMainTooltip": "메인 영역 최대화 (Alt+Shift+Enter)",
		"session.layout.maximizeTooltip": "최대화 (Alt+Shift+Enter)",
		"session.layout.menuLabel": "레이아웃 메뉴",
		"session.layout.minimize": "거터로 최소화",
		"session.layout.minimizeTooltip": "거터로 최소화 (Alt+Shift+Backspace)",
		"session.layout.namedScopeDefault": "{scope} — {layout}",
		"session.layout.namePlaceholder": "레이아웃 이름",
		"session.layout.placement.bottom": "하단",
		"session.layout.placement.bottom-left": "하단 왼쪽",
		"session.layout.placement.bottom-right": "하단 오른쪽",
		"session.layout.placement.center": "메인 영역",
		"session.layout.placement.left": "왼쪽",
		"session.layout.placement.left-bottom": "왼쪽 하단",
		"session.layout.placement.left-top": "왼쪽 상단",
		"session.layout.placement.right": "오른쪽",
		"session.layout.placement.right-bottom": "오른쪽 하단",
		"session.layout.placement.right-top": "오른쪽 상단",
		"session.layout.placeTab": "이 탭 배치",
		"session.layout.resizeTooltip": "끌어서 크기 조정 · 더블클릭하여 최대화",
		"session.layout.restore": "복원",
		"session.layout.restoreTooltip": "복원 (Alt+Shift+Enter)",
		"session.layout.save.current": "(현재: {name})",
		"session.layout.save.currentInherited": "(현재(상속): {name})",
		"session.layout.save.default": "새 세션의 기본값으로 설정",
		"session.layout.save.new": "새 레이아웃…",
		"session.layout.save.overwrite": "“{name}” 덮어쓰기",
		"session.layout.save.projectHelp": "전역 기본값은 나중에 설정 → 레이아웃에서, 프로젝트 기본값은 프로젝트 편집 대화상자에서 변경할 수 있습니다.",
		"session.layout.save.target": "저장 위치",
		"session.layout.save.title": "레이아웃 저장",
		"session.layout.save.worktreeHelp": "전역 기본값은 나중에 설정 → 레이아웃에서, 프로젝트/워크트리 기본값은 프로젝트 편집 대화상자에서 변경할 수 있습니다.",
		"session.layout.saveScopes.global": "전역",
		"session.layout.saveScopes.namedProject": "프로젝트 내 — {project}",
		"session.layout.saveScopes.project": "프로젝트 내",
		"session.layout.saveScopes.worktree": "워크트리 내",
		"session.layout.scopeDefaults.global": "전역 기본값",
		"session.layout.scopeDefaults.project": "프로젝트 기본값",
		"session.layout.scopeDefaults.worktree": "워크트리 기본값",
		"session.layout.select": "레이아웃 선택",
		"session.layout.singlePane": "단일 페인",
		"session.layout.tabPlacement": "탭 배치",
		"session.list.actionsLabel": "세션 작업",
		"session.list.activeAcrossProjects.hint": "실행 중인 프로세스나 읽지 않은 콘텐츠가 있는 세션 모두",
		"session.list.activeAcrossProjects.label": "모든 프로젝트의 활성 세션 표시",
		"session.list.activityAt": "마지막 활동: {date}",
		"session.list.archiveAge.days10": "10일",
		"session.list.archiveAge.days20": "20일",
		"session.list.archiveAge.days3": "3일",
		"session.list.archiveAge.days30": "30일",
		"session.list.archiveAge.days7": "7일",
		"session.list.archiveAge.hours24": "24시간",
		"session.list.archiveAge.months2": "2개월",
		"session.list.archiveAge.months3": "3개월",
		"session.list.archiveAge.months6": "6개월",
		"session.list.archiveOlder": "다음보다 오래된 세션 보관…",
		"session.list.archiveOlderFiltered": "다음보다 오래된 필터링된 세션 보관…",
		"session.list.collapseChildren": "하위 세션 접기",
		"session.list.compactView": "간략 보기",
		"session.list.detach": "상위에서 분리",
		"session.list.editProject": "프로젝트 편집",
		"session.move.action": "다른 프로젝트로 이동…",
		"session.move.title": "세션을 다른 프로젝트로 이동",
		"session.move.current": "현재 프로젝트",
		"session.move.destination": "대상 프로젝트",
		"session.move.chooseDestination": "대상 선택",
		"session.move.submit": "이동",
		"session.move.afterTurn": "이 턴이 끝난 후 이동",
		"session.move.enterTrusted": "이 세션은 신뢰하는 프로젝트로 들어가게 됩니다.",
		"session.move.leaveTrusted": "현재 프로젝트는 신뢰하는 상태이고 대상 프로젝트는 그렇지 않습니다. 신뢰 설정을 유지하거나 변경할 수 있습니다.",
		"session.move.requiresTrust": "Claude Code는 신뢰하는 대상을 요구합니다. 이 프로젝트에 실질적인 신뢰를 주는 설정을 선택하십시오.",
		"session.move.empty": "사용할 수 있는 대상 프로젝트가 없습니다.",
		"session.move.waiting": "현재 턴이 끝나기를 기다리는 중입니다.",
		"session.move.queued": "대기 중인 메시지: {count}개. 이동 후 대상 프로젝트에서 실행됩니다.",
		"session.move.response": "이 턴은 질문이나 도구 승인 요청에 대한 응답이 필요합니다.",
		"session.move.cancelQueue": "이 대기를 취소하면 대기 중인 메시지가 현재 프로젝트에서 실행됩니다.",
		"session.move.moving": "세션을 이동하는 중…",
		"session.move.success": "세션을 {project}(으)로 이동했습니다.",
		"session.move.offline": "연결할 수 없습니다. 다시 연결하여 이동 상태를 확인하십시오.",
		"session.move.nativeTrust": "Claude Code는 이 디렉터리에 대한 신뢰를 요구합니다.",
		"session.move.root": "Git 루트:",
		"session.move.manageTrust": "이 신뢰 설정으로는 이동을 마칠 수 없습니다. 다른 프로젝트를 고르거나 필요한 디렉터리의 신뢰를 관리한 뒤 다시 시도하십시오.",
		"session.move.reapply": "신뢰 다시 적용 후 재시도",
		"session.move.reapplyAfterTurn": "신뢰 다시 적용 후 이 턴이 끝나면 이동",
		"session.move.policy": "세션이 대상에 있습니다. 이동을 마치려면 그곳에서 권한 설정을 확인하십시오.",
		"session.move.repair": "대상 권한 적용",
		"session.move.repairAfterTurn": "이 턴이 끝난 후 권한 적용",
		"session.move.check": "위치 확인",
		"session.move.held": "보내지 않은 메시지",
		"session.move.uncertainSend": "전송 여부가 불확실합니다. TwiCC가 다시 보내기 전에 확인합니다.",
		"session.move.sendHere": "{project}에서 보내기",
		"session.move.heldSnapshot": "이 메시지는 대기 중입니다. 세션의 이동 대화상자에서 확인하거나 해제하십시오.",
		"session.move.copy.enable": "파일을 프로젝트로 복사",
		"session.move.copy.target": "복사 위치: {folder}",
		"session.move.copy.targetRoot": "프로젝트 루트",
		"session.move.copy.chooseFolder": "폴더 선택…",
		"session.move.copy.selectedFolder": "선택한 폴더: {folder}",
		"session.move.copy.newSubfolder": "새 하위 폴더(선택)",
		"session.move.copy.invalidSubfolder": "“/” 없이 폴더 이름 하나를 입력하십시오.",
		"session.move.copy.useFolder": "이 폴더 사용",
		"session.move.copy.tree": "복사할 파일",
		"session.move.copy.conflicts": "대상에 파일 {count}개가 이미 있습니다. 바꾸려면 “덮어쓰기”를 선택하십시오.",
		"session.move.copy.selectAll": "모두 선택",
		"session.move.copy.deselectAll": "모두 선택 해제",
		"session.move.copy.overwrite": "덮어쓰기",
		"session.move.copy.excluded.symlink": "세션 폴더 또는 대상에 있는 심볼릭 링크 — 복사하지 않음",
		"session.move.copy.excluded.vcs": "버전 관리 데이터 — 복사하지 않음",
		"session.move.copy.excluded.type_clash": "대상에서 파일/폴더 유형이 다름 — 복사하지 않음",
		"session.move.copy.truncated": "목록에 없는 새 파일이 {count}개 더 있습니다. 이 파일도 함께 복사됩니다.",
		"session.move.copy.empty": "세션 폴더가 비어 있습니다.",
		"session.move.copy.done": "복사 {copied}개, 덮어씀 {overwritten}개, 건너뜀 {skipped}개.",
		"session.move.copy.failedCopied": "복사한 파일({count}개):",
		"session.move.copy.failedOverwritten": "덮어쓴 파일({count}개):",
		"session.move.copy.andMore": "외 {count}개",
		"session.list.empty": "세션 없음",
		"session.list.expandChildren": "하위 세션 펼치기",
		"session.list.filterPlaceholder": "세션 필터링...",
		"session.list.fromParent": "↰ {parent}에서",
		"session.list.insertLink": "메시지에 멘션 삽입",
		"session.list.interrupt": "현재 턴 중단",
		"session.list.loadMoreFailed": "세션을 더 불러오지 못했습니다",
		"session.list.multiSelect": "다중 선택 모드",
		"session.list.mute": "알림 음소거",
		"session.list.noAdditionalSessions": "추가로 받은 세션이 없습니다",
		"session.list.noMatches": "일치하는 세션이 없습니다",
		"session.list.optionsTooltip": "세션 목록 옵션",
		"session.list.reattach": "상위에 다시 연결",
		"session.list.removeSidebarParent": "수동 상위 제거",
		"session.list.sections.active": "활성",
		"session.list.sections.activeElsewhere": "다른 곳에서 활성",
		"session.list.sections.pinned": "고정됨",
		"session.list.sections.pinnedElsewhere": "다른 곳에서 고정됨",
		"session.list.sections.selected": "선택됨",
		"session.list.share": "공유…",
		"session.list.showArchived": "보관된 세션 표시",
		"session.list.showAsTree": "세션을 트리로 표시",
		"session.list.showProviderIcons": "공급자 아이콘 표시",
		"session.list.sidebarPlacementFailed": "세션 그룹을 업데이트하지 못했습니다.",
		"session.list.sidebarPlacementSaved": "세션을 그룹으로 묶었습니다.",
		"session.list.stopping": "정지하는 중…",
		"session.list.unmute": "알림 음소거 해제",
		"session.list.unread": "읽지 않은 새 콘텐츠",
		"session.list.unreadProcess": "읽지 않은 새 콘텐츠 · {status}",
		"session.load.failed": "세션을 불러오지 못했습니다",
		"session.load.loading": "세션을 불러오는 중...",
		"session.load.notFound": "세션을 찾을 수 없습니다",
		"session.markdown.details": "자세히",
		"session.messages.emptyAssistant": "*{provider}이(가) 여기에 추가할 내용이 없었습니다.*",
		"session.messages.encryptedPrompt": "프롬프트가 Codex에 의해 암호화되어 있어 표시할 수 없습니다.",
		"session.notifications.activityTimeout": "{provider}이(가) 정지했습니다: 3시간 동안 활동이 없습니다",
		"session.notifications.agentStoppedBeforeAck": "에이전트가 메시지 수신을 확인하기 전에 정지했습니다.",
		"session.notifications.approval": "🖐️ {provider}이(가) 승인을 기다립니다",
		"session.notifications.attention": "{provider}이(가) 확인을 기다립니다",
		"session.notifications.body": "프로젝트: {project}\n세션: {session}",
		"session.notifications.creditsRemaining": "크레딧 {count}개가 남았습니다.",
		"session.notifications.creditsUsed": "크레딧 {used}개를 사용했습니다.",
		"session.notifications.creditsUsedOf": "크레딧 {limit}개 중 {used}개를 사용했습니다.",
		"session.notifications.enabledLabel": "알림 켜짐",
		"session.notifications.errors.update": "세션 알림을 업데이트하지 못했습니다",
		"session.notifications.extraUsageSentence": "{provider}이(가) 현재 요금제와 별도로 청구되는 추가 사용량 크레딧을 사용하고 있습니다.",
		"session.notifications.extraUsageTitle": "{provider} — 추가 사용량 시작됨",
		"session.notifications.finished": "{provider}이(가) 작업을 마쳤습니다",
		"session.notifications.instance": "인스턴스",
		"session.notifications.invalidTitle": "잘못된 제목",
		"session.notifications.invalidTitleDetail": "잘못된 세션 제목: {error}",
		"session.notifications.invalidTitleUnknown": "잘못된 세션 제목: 알 수 없는 오류",
		"session.notifications.moneyUsed": "{used} {currency}를 사용했습니다.",
		"session.notifications.moneyUsedOf": "{limit} {currency} 중 {used} {currency}를 사용했습니다.",
		"session.notifications.mute": "음소거",
		"session.notifications.mutedLabel": "음소거됨",
		"session.notifications.muteTooltip": "알림 켜짐 — 클릭하면 \"작업을 마쳤습니다\" 알림을 끄고 이 세션이 읽지 않음으로 표시되지 않게 합니다",
		"session.notifications.notConnected": "연결되지 않음",
		"session.notifications.peerAccepted": "\"{peer}\"이(가) 피어 요청을 수락했습니다",
		"session.notifications.peerDelivered": "\"{peer}\"에게 보낸 메시지{title}가 전달되었습니다",
		"session.notifications.peerDone": "\"{peer}\"이(가) 메시지{title}를 완료로 표시했습니다",
		"session.notifications.peerMessage": "{peer}의 메시지",
		"session.notifications.peerRefused": "\"{peer}\"에게 보낸 메시지{title}가 거절되었습니다",
		"session.notifications.peerReply": "{peer}의 응답",
		"session.notifications.peerRequest": "피어 요청",
		"session.notifications.peerRequestFrom": "{peer}의 피어 요청",
		"session.notifications.peerVerification": "\"{peer}\"이(가) 요청을 수락했습니다 — 활성화하려면 인증 코드 확인을 마치십시오",
		"session.notifications.providerDisabled": "{provider}에 보낼 수 없습니다: 비활성화되어 있습니다. 설정 → 공급자에서 활성화하십시오.",
		"session.notifications.question": "🖐️ {provider}의 질문이 있습니다",
		"session.notifications.settingsInvalid": "설정 값이 잘못되었습니다.",
		"session.notifications.shells": "백그라운드 셸 {count}개가 아직 실행 중입니다",
		"session.notifications.startTimeout": "{provider}이(가) 정지했습니다: 1분 안에 시작하지 못했습니다",
		"session.notifications.terminated": "{provider}이(가) 오류로 종료되었습니다",
		"session.notifications.turnFinished": "{provider}이(가) 턴을 마쳤습니다",
		"session.notifications.unknownError": "알 수 없는 오류",
		"session.notifications.unmuteTooltip": "음소거됨 — 클릭하면 \"작업을 마쳤습니다\" 알림과 읽지 않음 표시를 다시 켭니다",
		"session.notifications.updateAvailable": "TwiCC 새 버전(v{version})을 사용할 수 있습니다",
		"session.notifications.viewChanges": "변경 사항 보기",
		"session.orchestration.agentsCostTooltip": "생성된 에이전트를 포함한 누적 비용",
		"session.orchestration.annotations": "주석",
		"session.orchestration.childrenCostTooltip": "생성된 하위 세션을 포함한 누적 비용",
		"session.orchestration.collapse": "접기",
		"session.orchestration.contextUsage": "컨텍스트 창 사용량 (최대 {label})",
		"session.orchestration.cumulativeTime": "누적 시간",
		"session.orchestration.current": "현재",
		"session.orchestration.detached": "분리됨",
		"session.orchestration.detachedTooltip": "사이드바 트리에서 별도의 루트로 표시됩니다. 이 세션은 여전히 이 오케스트레이션에 속합니다.",
		"session.orchestration.expand": "펼치기",
		"session.orchestration.hiddenNote": "{icon} 표시가 있는 세션은 상위에 의해 숨김으로 생성되어 열 수 없습니다.",
		"session.orchestration.hiddenSession": "숨겨진 세션",
		"session.orchestration.lastModel": "마지막 사용 모델",
		"session.orchestration.loadError": "오케스트레이션 토폴로지를 불러오지 못했습니다.",
		"session.orchestration.loadingSubagents": "서브에이전트를 불러오는 중…",
		"session.orchestration.loadingTopology": "토폴로지를 불러오는 중…",
		"session.orchestration.noData": "오케스트레이션 데이터가 없습니다.",
		"session.orchestration.noLiveSessions": "실행 중인 생성 세션이 없습니다.",
		"session.orchestration.noRunningSubagent": "실행 중인 서브에이전트가 없습니다.",
		"session.orchestration.noSpawnedSessions": "이 세션은 아직 어떤 세션도 생성하지 않았습니다.",
		"session.orchestration.noSubagent": "서브에이전트가 없습니다.",
		"session.orchestration.now": "지금",
		"session.orchestration.refresh": "새로 고침",
		"session.orchestration.scrollBottom": "맨 아래로 스크롤",
		"session.orchestration.scrollTop": "맨 위로 스크롤",
		"session.orchestration.showAnnotations": "모든 주석 표시",
		"session.orchestration.showInactive": "비활성 표시",
		"session.orchestration.spawnedBy": "{parent}이(가) 생성",
		"session.orchestration.state": "상태",
		"session.orchestration.state.assistantTurn": "어시스턴트 턴",
		"session.orchestration.state.awaitingInput": "입력 대기 중",
		"session.orchestration.state.starting": "시작 중",
		"session.orchestration.state.stopped": "정지됨",
		"session.orchestration.state.userTurn": "사용자 턴",
		"session.orchestration.statusWithBackground": "{status} — {background}",
		"session.orchestration.subagentFallback": "서브에이전트 \"{name}\"",
		"session.orchestration.subagents": "서브에이전트",
		"session.orchestration.subagentsWorking": "서브에이전트 작업 중",
		"session.orchestration.summary.awaiting": "대기",
		"session.orchestration.summary.done": "완료",
		"session.orchestration.summary.idle": "유휴",
		"session.orchestration.summary.running": "실행 중",
		"session.orchestration.summary.spawnedSessions": "생성된 세션",
		"session.orchestration.summary.stateCount": "{state}: {count}개",
		"session.orchestration.totalCost": "총 비용",
		"session.orchestration.treeLabel": "표시할 트리",
		"session.orchestration.working": "작업 중",
		"session.peers.unknown": "알 수 없는 피어",
		"session.pending.approvalRequested": "도구 승인 요청됨",
		"session.pending.autoApproveHint": "권한 우회 모드: {delay} 안에 아무도 응답하지 않으면 이 요청은 자동으로 승인됩니다.",
		"session.pending.autoApproveHintCodex": "YOLO 모드: {delay} 안에 아무도 응답하지 않으면 이 요청은 자동으로 승인됩니다.",
		"session.pending.autoApproveIn": "{remaining} 후 자동 승인",
		"session.pending.autoApproving": "자동 승인 중…",
		"session.pending.autoDenyHint": "권한 우회 모드: {delay} 안에 아무도 응답하지 않으면 이 요청은 자동으로 거부됩니다.",
		"session.pending.autoDenyHintCodex": "YOLO 모드: {delay} 안에 아무도 응답하지 않으면 이 요청은 자동으로 거부됩니다.",
		"session.pending.autoDenyIn": "{remaining} 후 자동 거부",
		"session.pending.autoDenying": "자동 거부 중…",
		"session.pending.expand": "요청 펼치기",
		"session.pending.extraCount": "+{count}개 대기 중",
		"session.pending.maximize": "최대화",
		"session.pending.minimize": "최소화",
		"session.pending.moreWaiting": "이 요청 뒤에 {count}개 요청이 더 대기 중입니다",
		"session.pending.needsInput": "{provider}의 입력이 필요합니다",
		"session.pending.restore": "복원",
		"session.picker.active": "활성",
		"session.picker.allProjects": "모든 프로젝트",
		"session.picker.filterSessions": "세션 필터링…",
		"session.picker.loadingSessions": "세션을 불러오는 중…",
		"session.picker.loadMoreSessions": "세션 더 불러오기",
		"session.picker.noMatchingSession": "일치하는 세션이 없습니다.",
		"session.picker.pickProject": "프로젝트 선택…",
		"session.picker.pinned": "고정됨",
		"session.picker.sessionsFailed": "세션을 불러오지 못했습니다.",
		"session.picker.tryAgain": "다시 시도",
		"session.picker.workspaceProjects": "{workspace} 프로젝트",
		"session.pin.allProjects": "모든 프로젝트",
		"session.pin.everywhere": "모든 곳에 고정",
		"session.pin.label": "고정",
		"session.pin.none": "고정 안 됨",
		"session.pin.project": "프로젝트에 고정",
		"session.pin.scopeTooltip": "고정 위치: {scope}",
		"session.pin.tooltip": "세션 고정",
		"session.pin.workspace": "워크스페이스에 고정",
		"session.plan.claudePlan": "Claude 계획",
		"session.plan.missing": "{document} (없음)",
		"session.plan.noDocument": "선택된 계획 문서가 없습니다",
		"session.planImplementation.disconnected": "연결되지 않았습니다 — 잠시 후 다시 시도하십시오",
		"session.planImplementation.hint": "Codex가 위의 계획을 제안했습니다. 지금 구현하거나 계획 모드에서 계속 다듬으십시오.",
		"session.planImplementation.implement": "예, 이 계획을 구현",
		"session.planImplementation.implementHint": "Default로 전환하고 코딩을 시작합니다.",
		"session.planImplementation.newSession": "예, 새 세션에서 구현",
		"session.planImplementation.newSessionHint": "계획을 초기값으로 한 새 세션을 시작합니다. 이 세션은 계획 모드에 그대로 남습니다.",
		"session.planImplementation.planMissing": "이 세션에서 제안된 계획을 찾지 못했습니다 — 다시 시도하십시오",
		"session.planImplementation.stay": "아니요, 계획 모드 유지",
		"session.planImplementation.stayHint": "모델과 계획을 계속 세웁니다.",
		"session.planImplementation.title": "이 계획을 구현할까요?",
		"session.process.controlsLabel": "프로세스 제어",
		"session.process.forceKill": "강제 종료",
		"session.process.interrupt": "중단",
		"session.process.interruptTooltip": "현재 턴 중단 (세션은 유지됨)",
		"session.process.memoryUsageTooltip": "{provider} 메모리 사용량",
		"session.process.starting": "시작하는 중...",
		"session.process.stop": "정지",
		"session.process.stopAgent": "에이전트 정지",
		"session.process.stopAgentTooltip": "이 에이전트 정지",
		"session.process.stopping": "정지 중",
		"session.process.stopProviderTooltip": "{provider} 프로세스 정지",
		"session.process.turnDurationTooltip": "어시스턴트 턴 소요 시간",
		"session.projectless.rootReadOnly": "이 프로젝트는 프로젝트 없는 세션 폴더를 담고 있습니다. 이 프로젝트에서는 세션을 실행할 수 없습니다. 대신 프로젝트 없는 세션을 시작하십시오.",
		"session.projectless.trust": "신뢰…",
		"session.projectless.trustTitle": "세션 신뢰",
		"session.projectless.trustSwitch": "이 세션 신뢰",
		"session.projectless.trustDescription": "세션을 신뢰하면 Claude Code와 Codex가 그 세션의 파일에서 찾은 설정(설정, 훅, MCP 서버…)을 불러오고 모든 권한 모드를 사용할 수 있습니다. 신뢰하지 않으면 이 설정은 무시되고, 안전장치가 없는 모드는 차단됩니다.",
		"session.projectless.trustLoadFailed": "세션 신뢰를 불러오지 못했습니다.",
		"session.projectless.trustSaveFailed": "세션 신뢰를 저장하지 못했습니다.",
		"session.processState.assistant_turn": "어시스턴트 턴",
		"session.processState.dead": "종료됨",
		"session.processState.starting": "시작 중",
		"session.processState.user_turn": "사용자 턴",
		"session.project.openTooltip": "프로젝트로 이동",
		"session.questions.answerPlaceholder": "답변을 입력하세요...",
		"session.questions.cancelOther": "나머지 취소",
		"session.questions.cancelTooltip": "답변을 거절합니다. Claude가 이를 확인하고 진행 방법을 묻습니다.",
		"session.questions.clear": "답변 지우기",
		"session.questions.dismiss": "닫기",
		"session.questions.dismissHint": "답변 없이 닫습니다. Codex는 이를 취소로 처리합니다.",
		"session.questions.errors.saveAnswers": "질문 답변을 저장하지 못했습니다. 답변은 이 브라우저에 남아 있습니다.",
		"session.questions.moreOptions": "옵션 더 보기.",
		"session.questions.moreSubmitOptions": "제출 옵션 더 보기",
		"session.questions.other": "기타...",
		"session.questions.selectMultiple": "하나 이상 선택",
		"session.questions.selectOne": "하나 선택",
		"session.questions.submit": "제출",
		"session.questions.submitAnswers": "답변 제출",
		"session.questions.submitHint": "답변을 보냅니다.",
		"session.questions.submitPartial": "일부만 제출",
		"session.questions.submitPartialTooltip": "작성한 답변만 보내고 나머지는 Claude가 다시 묻게 합니다.",
		"session.questions.submitTooltip": "답변을 보냅니다. 모든 질문에 답하면 활성화됩니다.",
		"session.rename.automaticHint": "이 제목은 자동으로 생성되었습니다. 저장하면 확정되고 자동 업데이트가 중지됩니다.",
		"session.rename.contextHint": "{provider}가 작업하는 동안 이 세션에 더 설명적인 이름을 붙일 수 있습니다.",
		"session.rename.errors.empty": "제목은 비워 둘 수 없습니다",
		"session.rename.errors.generationFailed": "제목 제안을 생성하지 못했습니다.",
		"session.rename.errors.historyUnavailable": "이 세션의 기록을 사용할 수 없어 제목을 제안할 수 없습니다.",
		"session.rename.errors.noProvider": "제목을 생성할 수 있는 공급자가 없습니다.",
		"session.rename.errors.saveFailed": "세션 이름을 변경하지 못했습니다",
		"session.rename.errors.serverUnavailable": "서버에 연결하지 못했습니다.",
		"session.rename.errors.tooLong": "제목은 200자 이하여야 합니다",
		"session.rename.fallback": "(대체)",
		"session.rename.generating": "생성하는 중...",
		"session.rename.generatingModel": "{model} 모델로 생성하는 중...",
		"session.rename.maxLength": "최대 200자",
		"session.rename.placeholder": "세션 제목",
		"session.rename.regenerate": "다시 생성",
		"session.rename.retry": "다시 시도",
		"session.rename.suggestionLabel": "제안:",
		"session.rename.title": "세션 이름 변경",
		"session.rename.titleLabel": "제목",
		"session.rename.tryModel": "{model} 모델로 시도",
		"session.rename.useSuggestionHint": "위의 제안을 클릭하면 적용됩니다",
		"session.resync.description": "이 탭은 서버와 동기화가 끊겨 업데이트를 받지 못하고 있습니다.",
		"session.resync.reload": "지금 다시 로드",
		"session.resync.title": "업데이트가 유실되었습니다",
		"session.search.closeLabel": "검색 닫기",
		"session.search.closeTooltip": "닫기 (Escape)",
		"session.search.failed": "검색 실패",
		"session.search.indexUnavailable": "검색 인덱스를 사용할 수 없습니다",
		"session.search.matchesLabel": "이 세션의 일치 항목",
		"session.search.nextLabel": "다음 일치 항목",
		"session.search.nextTooltip": "다음 일치 항목 (Enter / F3)",
		"session.search.openTooltip": "대화에서 검색 ({shortcut})",
		"session.search.openTooltipPlain": "대화에서 검색",
		"session.search.partialMatch": "부분 일치 — 모든 검색어를 포함한 메시지가 없습니다",
		"session.search.placeholder": "세션에서 검색...",
		"session.search.position": "{current} / {total}",
		"session.search.previousLabel": "이전 일치 항목",
		"session.search.previousTooltip": "이전 일치 항목 (Shift+Enter / Shift+F3)",
		"session.selection.actionsLabel": "작업",
		"session.selection.archiveConfirmation": "세션 {count}개를 보관할까요?",
		"session.selection.cannotUndo": "이 작업은 되돌릴 수 없습니다.",
		"session.selection.count": "{count}개 선택됨",
		"session.selection.deleteDraftsConfirmation": "초안 {count}개를 삭제할까요?",
		"session.selection.exit": "선택 모드 종료",
		"session.selection.hintPointer": "Ctrl+클릭으로 세션을 추가하거나 제거하고, Shift+클릭으로 범위를 선택합니다.",
		"session.selection.hintPointerMac": "⌘+클릭으로 세션을 추가하거나 제거하고, Shift+클릭으로 범위를 선택합니다.",
		"session.selection.hintTouch": "세션을 탭하여 추가하거나 제거합니다.",
		"session.selection.read.idle": "소리 내어 읽기",
		"session.selection.read.loading": "요청 취소",
		"session.selection.read.playing": "읽기 중지",
		"session.selection.stopAndArchive": "정지 후 보관",
		"session.selection.stopConfirmation": "프로세스 {count}개를 정지할까요?",
		"session.selection.stopProcesses": "프로세스 정지",
		"session.selectionComment.addToMessage": "메시지에 추가",
		"session.selectionComment.attachFailed": "스크린샷을 첨부하지 못했습니다: {error}",
		"session.selectionComment.copied": "클립보드에 복사했습니다",
		"session.selectionComment.discardHint": "{note} 이 대화상자 바깥을 클릭하면 선택 항목과 입력한 댓글이 버려집니다.",
		"session.selectionComment.dismiss": "닫기",
		"session.selectionComment.includeScreenshot": "스크린샷 포함",
		"session.selectionComment.keyboardPlaceholder": "선택 사항인 댓글... ({keys}로 메시지에 추가)",
		"session.selectionComment.moveDialog": "대화상자 이동",
		"session.selectionComment.noComposer": "사용할 수 있는 세션 입력창이 없습니다",
		"session.selectionComment.noImage": "반환된 이미지가 없습니다",
		"session.selectionComment.note": "메모:",
		"session.selectionComment.placeholder": "선택 사항인 댓글...",
		"session.selectionComment.screenshot": "스크린샷",
		"session.selectionComment.screenshotFailed": "스크린샷 실패: {error}",
		"session.selectionComment.sendFailed": "선택 항목을 보내지 못했습니다: {error}",
		"session.selectionComment.sendToAgent": "에이전트에 보내기",
		"session.selectionComment.summarize": "선택 항목 요약",
		"session.selectionComment.summaryRetryTooltip": "요약 가용성 다시 확인: {reason}",
		"session.sendFailure.notDelivered": "메시지를 전달하지 못했습니다.",
		"session.sendFailure.midTurnNotTaken": "에이전트가 작업하는 중에 보냈지만 대화에 나타나지 않습니다. 에이전트가 받지 못했을 수 있습니다.",
		"session.sendFailure.unconfirmed": "이 메시지는 전달이 확인되지 않았습니다. 에이전트에 도달하지 않았을 수 있습니다(연결이 끊겼나요?).",
		"session.sendFailure.waitingEvidence": "전달이 확인되지 않았습니다. 원본 근거를 기다리는 중입니다.",
		"session.settings.defaultValue": "기본값: {value}",
		"session.sharing.activeLinksTooltip": "세션 공유 (활성 링크 {count}개)",
		"session.sharing.agentCreatedHidden": "에이전트가 생성함 (숨겨진 세션)",
		"session.sharing.createFailed": "생성 실패",
		"session.sharing.missingHostTooltip": "링크를 만들려면 설정 → 공유에서 공유 호스트를 구성하세요",
		"session.sharing.tooltip": "세션 공유",
		"session.sharing.unavailableHistory": "이 세션의 기록을 사용할 수 없어 공유할 수 없습니다",
		"session.sharing.updateFailed": "업데이트 실패",
		"session.speech.errors.cut": "오디오가 끝나기 전에 중단되었습니다",
		"session.speech.errors.gone": "오디오를 더 이상 사용할 수 없습니다",
		"session.speech.errors.identityRequired": "요약 식별자가 필요합니다",
		"session.speech.errors.initializing": "네이티브 음성 기능을 초기화하는 중입니다. 다시 시도하세요.",
		"session.speech.errors.nativeUnavailable": "네이티브 음성 기능을 사용할 수 없습니다. 이 페이지를 다시 여세요.",
		"session.speech.errors.noConfig": "활성 음성 읽기 설정이 없습니다",
		"session.speech.errors.refused": "브라우저가 오디오 재생을 거부했습니다",
		"session.speech.errors.requestFailed": "요청 실패 ({status})",
		"session.speech.errors.startFailed": "음성을 시작하지 못했습니다. 페이지를 다시 로드한 뒤 다시 시도하세요.",
		"session.speech.errors.summaryGone": "요약을 더 이상 사용할 수 없습니다",
		"session.speech.errors.unavailable": "음성 기능을 사용할 수 없습니다. 페이지를 다시 로드한 뒤 다시 시도하세요.",
		"session.speech.errors.unreachable": "TwiCC에 연결하지 못했습니다",
		"session.stats.activity.label": "활동",
		"session.stats.activity.tooltip": "마지막 활동",
		"session.stats.context.label": "컨텍스트",
		"session.stats.context.usageTooltip": "컨텍스트 창 사용량 (최대 {maximum})",
		"session.stats.cost.label": "비용",
		"session.stats.cost.tooltip": "세션 총비용",
		"session.stats.costSplit.label": "비용 구성",
		"session.stats.costSplit.tooltip": "메인 에이전트 비용 + 서브에이전트 비용",
		"session.stats.lines.label": "줄 수",
		"session.stats.lines.tooltip": "JSONL 파일의 줄 수",
		"session.stats.messages.label": "메시지",
		"session.stats.messages.tooltip": "메시지 턴 수",
		"session.stats.model.tooltip": "마지막으로 사용한 모델",
		"session.status.archived": "보관된 세션",
		"session.status.awaitingResponse": "응답을 기다리는 중",
		"session.status.draft": "초안",
		"session.status.filesDeletedLabel": "세션 파일 삭제됨",
		"session.status.filesDeletedTooltip": "세션 파일이 디스크에서 삭제되었습니다",
		"session.stopConfirmation.activeCrons": "이 세션에 활성 cron 작업이 {count}개 있습니다.",
		"session.stopConfirmation.cancel": "취소하고 프로세스 유지",
		"session.stopConfirmation.cronWarning": "프로세스를 수동으로 정지하면 활성 cron 작업이 모두 취소됩니다. 프로세스가 다시 시작되어도 자동으로 복원되지 않습니다.",
		"session.stopConfirmation.restoreHint": "나중에 에이전트에게 다시 설정해 달라고 요청할 수 있습니다.",
		"session.stopConfirmation.stop": "프로세스 정지",
		"session.stopConfirmation.stopAndArchive": "정지 후 보관",
		"session.summary.cancelled": "요약 요청이 취소되었습니다",
		"session.summary.cannotSummarize": "이 메시지는 요약할 수 없습니다.",
		"session.summary.changedReadAgain": "메시지가 변경되었습니다. 요약을 다시 읽으세요.",
		"session.summary.changedTryAgain": "메시지가 변경되었습니다. 다시 시도하세요.",
		"session.summary.checkEngineFailed": "요약 엔진 가용성을 확인하지 못했습니다.",
		"session.summary.checkingEngine": "요약 엔진 가용성을 확인하는 중…",
		"session.summary.copied": "클립보드에 복사했습니다",
		"session.summary.copy": "요약 복사",
		"session.summary.copyFailed": "요약을 복사하지 못했습니다",
		"session.summary.httpFailed": "요약 요청 실패 ({status})",
		"session.summary.loadFailed": "요약을 불러오지 못했습니다",
		"session.summary.lookupFailed": "요약 조회에 실패했습니다",
		"session.summary.lookupInvalid": "잘못된 요약 조회 응답입니다",
		"session.summary.messageLabel": "메시지 요약",
		"session.summary.notFinished": "이 메시지는 아직 완료되지 않았습니다.",
		"session.summary.requestFailed": "요약 요청이 실패했습니다",
		"session.summary.retryAvailability": "가용성 확인 다시 시도",
		"session.summary.show": "요약 표시",
		"session.summary.showOriginal": "원본 메시지 표시",
		"session.summary.sourceUnavailable": "이 소스는 요약 생성에 사용할 수 없습니다.",
		"session.summary.streamFailed": "요약 스트림이 실패했습니다",
		"session.summary.streamInvalid": "잘못된 요약 스트림입니다",
		"session.summary.streamStopped": "요약 스트림이 끝나기 전에 중단되었습니다",
		"session.summary.summarize": "메시지 요약",
		"session.summary.title": "요약",
		"session.switcher.displayed": "표시된 세션",
		"session.switcher.newSession": "새 세션",
		"session.switcher.recent": "최근 세션",
		"session.switcher.switchHint": "{shortcut}로 전환",
		"session.tabs.artifacts": "아티팩트",
		"session.tabs.browser": "브라우저",
		"session.tabs.chat": "채팅",
		"session.tabs.close": "탭 닫기",
		"session.tabs.files": "파일",
		"session.tabs.git": "Git",
		"session.tabs.orchestration": "오케스트레이션",
		"session.tabs.plan": "계획",
		"session.tabs.tasks": "작업",
		"session.tabs.terminal": "터미널",
		"session.tabs.unnamedAgent": "에이전트 \"{name}\"",
		"session.tabs.workflows": "워크플로",
		"session.timeline.viewLabel": "타임라인에서 보기",
		"session.timeline.openTooltip": "모든 프로젝트의 타임라인에서 이 세션을 표시합니다",
		"session.tasks.allDone": "작업 {total}개 모두 완료",
		"session.tasks.doneCount": "작업 {total}개 중 {done}개 완료",
		"session.tasks.doneLabel": "완료한 작업",
		"session.tasks.empty": "작업 없음",
		"session.tasks.progress": "{total}개 중 {done}개 완료",
		"session.terminal.archived": "세션이 보관되어 터미널 연결이 끊겼습니다.",
		"session.terminal.authenticationFailed": "인증에 실패했습니다.",
		"session.terminal.clipboardDenied": "클립보드 접근이 거부되었습니다",
		"session.terminal.connected": "연결되었습니다.",
		"session.terminal.connectedTmux": "연결되었습니다 (tmux).",
		"session.terminal.copied": "클립보드에 복사했습니다",
		"session.terminal.disconnected": "연결이 끊겼습니다.",
		"session.terminal.disconnectHint": "(연결을 끊으려면 Ctrl+D 또는 \"exit\" 입력)",
		"session.terminal.input": "터미널 입력",
		"session.terminal.persists": "(연결이 끊겨도 세션이 유지됩니다)",
		"session.terminal.reconnecting": "다시 연결하는 중...",
		"session.terminal.tmuxArchived": "(보관된 세션에서는 tmux가 비활성화됩니다)",
		"session.terminal.tmuxDraft": "(초안 세션에서는 tmux가 비활성화됩니다)",
		"session.terminal.tooMuchOutput": "출력이 너무 많아 알림을 제공할 수 없습니다. 행을 직접 이동하여 읽으세요",
		"session.timeline.actor": "행위자: {value}",
		"session.timeline.actorName": "행위자 이름: {value}",
		"session.timeline.actorRef": "행위자 참조: {value}",
		"session.timeline.answered": "질문에 답변함",
		"session.timeline.questionPartial": "질문에 일부만 답변함",
		"session.timeline.questionDeclined": "질문을 거절함",
		"session.timeline.questionInterrupted": "질문이 답변되지 않음",
		"session.timeline.answers.label": "답변",
		"session.timeline.answers.outcome.answered": "답변함",
		"session.timeline.answers.outcome.partial": "일부 답변",
		"session.timeline.answers.outcome.skipped": "답변 안 함",
		"session.timeline.answers.outcome.declined": "거절함",
		"session.timeline.answers.outcome.interrupted": "답변 없음",
		"session.timeline.answers.skipped": "건너뜀",
		"session.timeline.answers.secret": "답변함 (숨김)",
		"session.timeline.answers.freeText": "자유 텍스트",
		"session.timeline.answers.yes": "예",
		"session.timeline.answers.no": "아니요",
		"session.timeline.answers.viaCli": "CLI 경유",
		"session.timeline.answers.viaCliFrom": "CLI 경유, {session}에서",
		"session.timeline.answers.quoted": "“{text}”",
		"session.timeline.approvalHandled": "승인 처리됨",
		"session.timeline.archived": "보관됨",
		"session.timeline.assistantMessage": "어시스턴트 메시지",
		"session.timeline.author.byAgent": "에이전트가 작성{via}",
		"session.timeline.author.byYou": "내가 작성{via}",
		"session.timeline.author.external": "외부 MCP 클라이언트가 작성",
		"session.timeline.author.externalNamed": "{name} 작성 (외부 MCP)",
		"session.timeline.author.peer": "피어가 작성",
		"session.timeline.author.peerClaimed": "{name} 작성 (주장된 이름)",
		"session.timeline.author.peerNamed": "{name} 작성",
		"session.timeline.author.session": "{session}이(가) 작성{via}",
		"session.timeline.automatic": "자동",
		"session.timeline.manual": "수동",
		"session.timeline.backendMachineRestart": "컴퓨터 재시작 후 TwiCC가 시작되었습니다",
		"session.timeline.backendStarted": "TwiCC가 시작되었습니다",
		"session.timeline.backendStopped": "TwiCC가 정지되었습니다",
		"session.timeline.backendUnexpectedStop": "TwiCC가 예기치 않게 정지되었습니다",
		"session.timeline.background.goal": "목표",
		"session.timeline.background.wakeup": "{time}에 깨우기",
		"session.timeline.bootId": "부팅 ID: {value}",
		"session.timeline.crashed": "프로세스가 충돌했습니다",
		"session.timeline.createdBy": "{session}이(가) 세션을 생성했습니다",
		"session.timeline.createdTerminalBy": "터미널에서 생성된 세션 ({session}이(가) 실행)",
		"session.timeline.cronTimeout": "cron 재시작 시간 초과",
		"session.timeline.deadAtBoot": "부팅 시 종료된 상태로 발견됨",
		"session.timeline.deniedAutomatically": "승인이 자동으로 거부되었습니다",
		"session.timeline.detached": "상위에서 분리됨",
		"session.timeline.detectedBoot": "부팅 시 감지됨 {time}",
		"session.timeline.estimated": "추정: 이 시각 또는 그 이전에 발생했습니다",
		"session.timeline.filters.activity": "활동",
		"session.timeline.filters.agentCliMcp": "CLI/MCP 경유 에이전트",
		"session.timeline.filters.all": "전체",
		"session.timeline.filters.approvalsQuestions": "승인, 질문",
		"session.timeline.filters.automatic": "자동",
		"session.timeline.filters.createdRenamed": "생성, 이름 변경",
		"session.timeline.filters.doneBy": "수행자",
		"session.timeline.filters.events": "이벤트",
		"session.timeline.filters.externalMcp": "외부 MCP",
		"session.timeline.filters.messages": "메시지",
		"session.timeline.filters.messagesHint": "사용자 메시지, 어시스턴트 최종 응답",
		"session.timeline.filters.compactions": "압축",
		"session.timeline.filters.mutedIncluded": "음소거 포함",
		"session.timeline.filters.organization": "분류",
		"session.timeline.filters.organizationHint": "보관, 숨김, 음소거, 고정, 분리",
		"session.timeline.filters.peer": "피어",
		"session.timeline.filters.peers": "피어",
		"session.timeline.filters.peersHint": "페어링, 메시지",
		"session.timeline.filters.processes": "프로세스",
		"session.timeline.filters.provider": "공급자",
		"session.timeline.filters.session": "세션",
		"session.timeline.filters.sessionAgent": "세션의 에이전트",
		"session.timeline.filters.sessions": "세션",
		"session.timeline.filters.settings": "설정",
		"session.timeline.filters.settingsHint": "모델, 추론 강도, 권한",
		"session.timeline.filters.startedEnded": "시작, 종료",
		"session.timeline.filters.startedResumedEnded": "시작, 재개, 종료",
		"session.timeline.filters.requestedCompleted": "요청, 완료",
		"session.timeline.filters.startedStopped": "시작, 정지",
		"session.timeline.filters.triggers": "턴 트리거",
		"session.timeline.filters.triggersHint": "cron, 깨우기, 백그라운드 작업, 공지",
		"session.timeline.filters.turns": "턴",
		"session.timeline.filters.unknown": "알 수 없음",
		"session.timeline.filters.waitingYou": "내 응답 대기",
		"session.timeline.filters.waits": "대기",
		"session.timeline.filters.waitsProblems": "대기 및 문제",
		"session.timeline.filters.workflows": "워크플로",
		"session.timeline.filters.you": "나",
		"session.timeline.fromProduct": "{product}에서",
		"session.timeline.fromProvider": "공급자에서",
		"session.timeline.hidden": "숨김",
		"session.timeline.idleTimeout": "유휴 타임아웃",
		"session.timeline.inputHandled": "입력 처리됨",
		"session.timeline.loginRequired": "프로세스 정지됨: 로그인 필요",
		"session.timeline.muted": "음소거됨",
		"session.timeline.newTitle": "새 제목",
		"session.timeline.noActivity": "프로세스 정지됨: 활동 없음",
		"session.timeline.noAnswerMinutes": "{count}분 동안 응답 없음",
		"session.timeline.noAnswerSeconds": "{count}초 동안 응답 없음",
		"session.timeline.oldTitle": "이전 제목",
		"session.timeline.peer.acceptedByPeer": "{peer}가 페어링을 수락함",
		"session.timeline.peer.acceptedByYou": "{peer}와의 페어링 수락됨",
		"session.timeline.peer.broken": "{peer}와의 관계가 끊어짐",
		"session.timeline.peer.brokenAddressChanged": "{peer}와의 관계가 끊어짐: 피어 주소가 변경됨",
		"session.timeline.peer.brokenAddressDisabled": "{peer}와의 관계가 끊어짐: 피어 주소가 비활성화됨",
		"session.timeline.peer.brokenRejected": "{peer}와의 관계가 끊어짐: {peer}가 자격 증명을 거부함",
		"session.timeline.peer.claimedTag": "주장된 이름",
		"session.timeline.peer.messageDelivered": "{peer}의 메시지 전달됨",
		"session.timeline.peer.messageDone": "{peer}의 메시지 완료 처리됨",
		"session.timeline.peer.messageFailed": "{peer}에게 보낸 메시지를 보내지 못함",
		"session.timeline.peer.messageLinked": "{peer}의 메시지가 세션에 연결됨",
		"session.timeline.peer.messageReceived": "{peer}의 메시지",
		"session.timeline.peer.messageRefused": "{peer}의 메시지 거절됨",
		"session.timeline.peer.messageSent": "{peer}에게 메시지 보냄",
		"session.timeline.peer.nameRemoved": "피어 {old}의 이름이 제거됨",
		"session.timeline.peer.named": "피어 이름을 {new}로 지정함",
		"session.timeline.peer.projectAttachedIn": "{peer}의 메시지에 프로젝트 설정됨",
		"session.timeline.peer.projectAttachedOut": "{peer}에게 보낸 메시지에 프로젝트 설정됨",
		"session.timeline.peer.projectRemovedIn": "{peer}의 메시지에서 프로젝트 제거됨",
		"session.timeline.peer.projectRemovedOut": "{peer}에게 보낸 메시지에서 프로젝트 제거됨",
		"session.timeline.peer.reconnectCancelled": "{peer}에 대한 다시 연결 요청 취소됨",
		"session.timeline.peer.reconnectReceived": "{peer}가 다시 연결을 요청함",
		"session.timeline.peer.reconnectRefused": "{peer}의 다시 연결 요청 거절됨",
		"session.timeline.peer.reconnectSent": "{peer}에게 다시 연결 요청 보냄",
		"session.timeline.peer.reconnectWithdrawn": "{peer}가 다시 연결 요청을 철회함",
		"session.timeline.peer.redeliveredTag": "재전송됨",
		"session.timeline.peer.renamed": "피어 {old}의 이름을 {new}로 변경함",
		"session.timeline.peer.renamedUnknown": "피어 이름 변경됨",
		"session.timeline.peer.requestCancelled": "{peer}와의 요청 취소됨",
		"session.timeline.peer.requestCancelledAddressChanged": "{peer}와의 요청 취소됨: 피어 주소가 변경됨",
		"session.timeline.peer.requestCancelledAddressDisabled": "{peer}와의 요청 취소됨: 피어 주소가 비활성화됨",
		"session.timeline.peer.requestReceived": "{peer}의 페어링 요청",
		"session.timeline.peer.requestRefused": "{peer}의 페어링 요청 거절됨",
		"session.timeline.peer.requestRemovedReceived": "{peer}의 페어링 요청 제거됨",
		"session.timeline.peer.requestRemovedSent": "{peer}에 대한 페어링 요청 제거됨",
		"session.timeline.peer.requestSent": "{peer}에게 페어링 요청 보냄",
		"session.timeline.peer.requestVerified": "{peer}가 인증 코드를 입력함",
		"session.timeline.peer.resolvedDelivered": "{peer}가 내 메시지를 전달함",
		"session.timeline.peer.resolvedDone": "{peer}가 내 메시지를 처리 완료함",
		"session.timeline.peer.resolvedOther": "{peer}가 내 메시지 상태를 변경함",
		"session.timeline.peer.resolvedRefused": "{peer}가 내 메시지를 거절함",
		"session.timeline.peer.revoked": "{peer}와의 관계 해지됨",
		"session.timeline.peer.unknownPeer": "피어",
		"session.timeline.peer.withTitle": "{label}: {title}",
		"session.timeline.pinned": "고정됨",
		"session.timeline.precision": "정밀도: {value}",
		"session.timeline.processId": "프로세스 ID: {pid}",
		"session.timeline.processKilled": "프로세스 강제 종료됨",
		"session.timeline.processLost": "프로세스 유실됨",
		"session.timeline.processResumed": "프로세스 재개됨",
		"session.timeline.processSettings": "설정 적용을 위해 프로세스 재시작됨",
		"session.timeline.processStarted": "프로세스 시작됨",
		"session.timeline.processStopped": "프로세스 정지됨",
		"session.timeline.projectChanged": "프로젝트 {old}{arrow}{new}",
		"session.timeline.question": "내게 온 질문",
		"session.timeline.reason": "이유: {value}",
		"session.timeline.reattached": "상위에 다시 연결됨",
		"session.timeline.renamed": "이름 변경 {old}{arrow}{new}",
		"session.timeline.requestFailed": "타임라인 요청 실패 ({status})",
		"session.timeline.scopeAll": "모든 프로젝트",
		"session.timeline.scopeProject": "프로젝트",
		"session.timeline.scopeWorkspace": "워크스페이스",
		"session.timeline.sessionArchived": "세션 보관됨",
		"session.timeline.sessionCreated": "세션 생성됨",
		"session.timeline.sessionCreatedTerminal": "터미널에서 세션 생성됨",
		"session.timeline.settings.changed": "설정 변경됨",
		"session.timeline.settings.default": "기본",
		"session.timeline.settings.mode": "권한 모드 설정: {changes}",
		"session.timeline.settings.more": ", 외 {count}개",
		"session.timeline.settings.off": "끔",
		"session.timeline.settings.on": "켬",
		"session.timeline.settings.plain": "{changes}",
		"session.timeline.settings.retired": "모델 업그레이드됨(지원 종료): {changes}",
		"session.timeline.shutdown": "TwiCC 종료",
		"session.timeline.startFailed": "프로세스 시작 실패",
		"session.timeline.startTimeout": "프로세스 정지됨: 시작 시간 초과",
		"session.timeline.titleCleared": "제목 지움",
		"session.timeline.titled": "제목 지정: {title}",
		"session.timeline.to": "→",
		"session.timeline.turnEnded": "턴 종료됨",
		"session.timeline.turnStarted": "턴 시작됨",
		"session.timeline.turnEndedIn": "턴이 {duration} 만에 종료됨",
		"session.timeline.turnRunningFor": "턴 실행 중 {duration} …",
		"session.timeline.turnStopped": "오류로 턴 정지됨",
		"session.timeline.turnStoppedAfter": "오류로 {duration} 후 턴 정지됨",
		"session.timeline.turnTrigger.cron": "cron으로 시작",
		"session.timeline.turnTrigger.wakeup": "예약된 깨우기",
		"session.timeline.turnTrigger.backgroundTask": "백그라운드 작업 종료됨",
		"session.timeline.turnTrigger.shellNotice": "TwiCC 알림",
		"session.timeline.turnTrigger.cronRestore": "cron 복원됨",
		"session.timeline.turnTrigger.cronRenewal": "cron 갱신됨",
		"session.timeline.turnTrigger.errorResume": "오류 후 재개",
		"session.timeline.turnTrigger.attachmentsOnly": "첨부 파일만 있는 메시지 ({count})",
		"session.timeline.turnTrigger.unknown": "턴이 자동으로 시작됨",
		"session.timeline.stopError.auth": "로그인 필요",
		"session.timeline.stopError.limit": "사용량 한도",
		"session.timeline.stopError.unavailable": "공급자 사용 불가",
		"session.timeline.stopError.context": "대화가 너무 김",
		"session.timeline.stopError.refused": "요청 거부됨",
		"session.timeline.stopError.provider": "공급자 오류",
		"session.timeline.stopError.crash": "오류",
		"session.timeline.compactionRequested": "압축 요청됨",
		"session.timeline.compactionCompleted": "압축 완료됨",
		"session.timeline.unarchived": "보관 해제됨",
		"session.timeline.unhidden": "숨김 해제됨",
		"session.timeline.unmuted": "음소거 해제됨",
		"session.timeline.unpinned": "고정 해제됨",
		"session.timeline.userMessage": "사용자 메시지",
		"session.timeline.version": "버전: {value}",
		"session.timeline.via": "경유: {value}",
		"session.timeline.waitingApproval": "승인 대기 중",
		"session.timeline.waitingInput": "입력 대기 중",
		"session.timeline.wasScope": "이전 {scope}",
		"session.timeline.withTool": "{label} ({tool})",
		"session.timeline.workflowCancelled": "워크플로 취소됨",
		"session.timeline.workflowCompleted": "워크플로 완료됨",
		"session.timeline.workflowEnded": "워크플로 종료됨",
		"session.timeline.workflowEndedStatus": "워크플로 종료됨 ({status})",
		"session.timeline.workflowFailed": "워크플로 실패",
		"session.timeline.workflowInterrupted": "워크플로 중단됨",
		"session.timeline.workflowName": "워크플로: {name}",
		"session.timeline.workflowPaused": "워크플로 일시 중지됨",
		"session.timeline.workflowResumed": "워크플로 재개됨",
		"session.timeline.workflowRunId": "실행 ID: {id}",
		"session.timeline.workflowStarted": "워크플로 시작됨",
		"session.timeline.workflowStopped": "워크플로 정지됨",
		"session.timeline.workflowTaskId": "작업 ID: {id}",
		"session.timelineSpeech.allProjects": "모든 프로젝트",
		"session.timelineSpeech.compactionCompleted": "압축을 완료했습니다.",
		"session.timelineSpeech.peer.intro": "피어 메시징.",
		"session.timelineSpeech.peer.received": "{peer}가 메시지를 보냈습니다.",
		"session.timelineSpeech.peer.receivedNoPeer": "피어가 메시지를 보냈습니다.",
		"session.timelineSpeech.peer.reply": "{peer}가 내 메시지에 답했습니다: {title}.",
		"session.timelineSpeech.peer.replyNoPeer": "피어가 내 메시지에 답했습니다: {title}.",
		"session.timelineSpeech.peer.replyNoTitle": "{peer}가 내 메시지에 답했습니다.",
		"session.timelineSpeech.peer.replyNoPeerNoTitle": "피어가 내 메시지에 답했습니다.",
		"session.timelineSpeech.peer.requestReceived": "새 페어링 요청이 도착했습니다.",
		"session.timelineSpeech.peer.reconnectReceived": "다시 연결 요청이 도착했습니다.",
		"session.timelineSpeech.peer.requestVerified": "인증 코드가 입력되었습니다: 요청을 승인할 수 있습니다.",
		"session.timelineSpeech.peer.acceptedByPeer": "{peer}가 내 페어링 요청을 수락했습니다.",
		"session.timelineSpeech.peer.acceptedByPeerNoPeer": "피어가 내 페어링 요청을 수락했습니다.",
		"session.timelineSpeech.peer.reconnectAccepted": "{peer}가 다시 연결을 수락했습니다.",
		"session.timelineSpeech.peer.reconnectAcceptedNoPeer": "피어가 다시 연결을 수락했습니다.",
		"session.timelineSpeech.peer.resolvedDelivered": "{peer}가 내 메시지를 에이전트에 전달했습니다: {title}.",
		"session.timelineSpeech.peer.resolvedDeliveredNoPeer": "피어가 내 메시지를 에이전트에 전달했습니다: {title}.",
		"session.timelineSpeech.peer.resolvedDeliveredNoTitle": "{peer}가 내 메시지를 에이전트에 전달했습니다.",
		"session.timelineSpeech.peer.resolvedDeliveredNoPeerNoTitle": "피어가 내 메시지를 에이전트에 전달했습니다.",
		"session.timelineSpeech.peer.resolvedDone": "{peer}가 내 메시지를 처리했습니다: {title}.",
		"session.timelineSpeech.peer.resolvedDoneNoPeer": "피어가 내 메시지를 처리했습니다: {title}.",
		"session.timelineSpeech.peer.resolvedDoneNoTitle": "{peer}가 내 메시지를 처리했습니다.",
		"session.timelineSpeech.peer.resolvedDoneNoPeerNoTitle": "피어가 내 메시지를 처리했습니다.",
		"session.timelineSpeech.peer.resolvedRefused": "{peer}가 내 메시지를 거절했습니다: {title}.",
		"session.timelineSpeech.peer.resolvedRefusedNoPeer": "피어가 내 메시지를 거절했습니다: {title}.",
		"session.timelineSpeech.peer.resolvedRefusedNoTitle": "{peer}가 내 메시지를 거절했습니다.",
		"session.timelineSpeech.peer.resolvedRefusedNoPeerNoTitle": "피어가 내 메시지를 거절했습니다.",
		"session.timelineSpeech.peer.broken": "{peer}가 더 이상 메시지를 받지 않습니다: 관계가 끊어졌습니다.",
		"session.timelineSpeech.peer.brokenNoPeer": "피어가 더 이상 메시지를 받지 않습니다: 관계가 끊어졌습니다.",
		"session.timelineSpeech.peer.failed": "{peer}에게 메시지를 보내지 못했습니다: {title}.",
		"session.timelineSpeech.peer.failedNoPeer": "피어에게 메시지를 보내지 못했습니다: {title}.",
		"session.timelineSpeech.peer.failedNoTitle": "{peer}에게 메시지를 보내지 못했습니다.",
		"session.timelineSpeech.peer.failedNoPeerNoTitle": "피어에게 메시지를 보내지 못했습니다.",
		"session.timelineSpeech.peer.sentByAgent": "에이전트가 {peer}에게 메시지를 보냈습니다: {title}.",
		"session.timelineSpeech.peer.sentByAgentNoPeer": "에이전트가 피어에게 메시지를 보냈습니다: {title}.",
		"session.timelineSpeech.peer.sentByAgentNoTitle": "에이전트가 {peer}에게 메시지를 보냈습니다.",
		"session.timelineSpeech.peer.sentByAgentNoPeerNoTitle": "에이전트가 피어에게 메시지를 보냈습니다.",
		"session.timelineSpeech.peer.sentByExternal": "외부 클라이언트가 {peer}에게 메시지를 보냈습니다: {title}.",
		"session.timelineSpeech.peer.sentByExternalNoPeer": "외부 클라이언트가 피어에게 메시지를 보냈습니다: {title}.",
		"session.timelineSpeech.peer.sentByExternalNoTitle": "외부 클라이언트가 {peer}에게 메시지를 보냈습니다.",
		"session.timelineSpeech.peer.sentByExternalNoPeerNoTitle": "외부 클라이언트가 피어에게 메시지를 보냈습니다.",
		"session.timelineSpeech.peer.reconnectWithdrawn": "다시 연결 요청이 철회되었습니다.",
		"session.timelineSpeech.wait.question": "답할 질문이 있습니다.",
		"session.timelineSpeech.wait.form": "작성할 양식이 있습니다.",
		"session.timelineSpeech.wait.link": "열어야 할 링크가 있습니다.",
		"session.timelineSpeech.wait.planReady": "계획이 준비되어 결정을 기다리고 있습니다.",
		"session.timelineSpeech.wait.planApproval": "계획이 승인을 기다리고 있습니다.",
		"session.timelineSpeech.wait.autoReview": "자동 검토가 작업을 거부했습니다: 결정이 필요합니다.",
		"session.timelineSpeech.wait.command": "셸 명령이 승인을 기다리고 있습니다.",
		"session.timelineSpeech.wait.files": "파일 변경이 승인을 기다리고 있습니다.",
		"session.timelineSpeech.wait.web": "웹 접근이 승인을 기다리고 있습니다.",
		"session.timelineSpeech.wait.permissions": "추가 권한 요청이 있습니다.",
		"session.timelineSpeech.wait.mcpTool": "MCP 도구가 승인을 기다리고 있습니다.",
		"session.timelineSpeech.wait.approval": "승인 요청이 있습니다.",
		"session.timelineSpeech.wait.request": "요청이 있습니다.",
		"session.timelineSpeech.stop.auth": "세션이 정지되었습니다: 다시 로그인해야 합니다.",
		"session.timelineSpeech.stop.limit": "세션이 정지되었습니다: 사용량 한도에 도달했습니다.",
		"session.timelineSpeech.stop.unavailable": "세션이 정지되었습니다: 지금은 공급자를 사용할 수 없습니다.",
		"session.timelineSpeech.stop.context": "세션이 정지되었습니다: 대화가 너무 깁니다.",
		"session.timelineSpeech.stop.refused": "세션이 정지되었습니다: 공급자가 요청을 거부했습니다.",
		"session.timelineSpeech.stop.provider": "공급자 오류로 세션이 정지되었습니다.",
		"session.timelineSpeech.stop.crash": "오류로 세션이 정지되었습니다.",
		"session.timelineSpeech.loadFailed": "일부 메시지를 불러오지 못했습니다. 타임라인 읽기를 다시 켜십시오.",
		"session.timelineSpeech.startFailed": "타임라인 읽기를 시작하지 못했습니다. 다시 시도하십시오.",
		"session.timelineSpeech.backlogSkipped": "중단 중에 받은 메시지는 읽지 않습니다. 자동 읽기가 다시 시작됩니다.",
		"session.timelineSpeech.summaryUnavailable": "요약을 사용할 수 없습니다",
		"session.title.newSession": "새 세션",
		"session.title.untitled": "제목 없는 세션",
		"session.toast.goToSession": "세션으로 이동",
		"session.toast.projectLabel": "프로젝트:",
		"session.toast.sessionLabel": "세션:",
		"session.toast.unknownTitle": "알 수 없음",
		"session.tools.agentRunningFor": "에이전트 실행 중 {duration}",
		"session.tools.arguments": "인수",
		"session.tools.command": "명령",
		"session.tools.control.agentOutput": "에이전트 출력",
		"session.tools.control.encrypted": "암호화된 메시지",
		"session.tools.control.followupTask": "후속 작업",
		"session.tools.control.interruptAgent": "에이전트 중단",
		"session.tools.control.sendMessage": "메시지 보내기",
		"session.tools.control.stopAgent": "에이전트 정지",
		"session.tools.count": "{count}개 도구",
		"session.tools.details": "상세",
		"session.tools.diff.search": "편집기에서 검색",
		"session.tools.diff.wrap": "줄바꿈",
		"session.tools.edit.fragmentLineNumbers": "표시되는 줄 번호는 실제 파일 위치가 아니라 편집한 조각을 기준으로 합니다.",
		"session.tools.emptyThinking": "사고 내용이 없습니다",
		"session.tools.files": "파일",
		"session.tools.goal.changes": "변경: {fields}",
		"session.tools.goal.otherChanges": "기타 변경: {fields}",
		"session.tools.goal.status": "상태: {status}",
		"session.tools.goal.statuses.active": "진행 중",
		"session.tools.goal.statuses.blocked": "차단됨",
		"session.tools.goal.statuses.budgetLimited": "예산 제한",
		"session.tools.goal.statuses.complete": "완료",
		"session.tools.goal.statuses.paused": "일시 중지",
		"session.tools.goal.statuses.usageLimited": "사용량 제한",
		"session.tools.grep": "Grep",
		"session.tools.grep.fileType": "{fileType} 파일에서",
		"session.tools.grep.path": "{path}에서",
		"session.tools.grep.patternPath": "{path}에서 {pattern}",
		"session.tools.grep.patternType": "{fileType} 파일에서 {pattern}",
		"session.tools.grep.patternTypePath": "{path}의 {fileType} 파일에서 {pattern}",
		"session.tools.grep.typePath": "{path}의 {fileType} 파일에서",
		"session.tools.grepSummary.path": "{path}에서 {pattern}",
		"session.tools.grepSummary.type": "{type} 파일에서 {pattern}",
		"session.tools.grepSummary.typeAndPath": "{path}의 {type} 파일에서 {pattern}",
		"session.tools.headers.agent": "에이전트",
		"session.tools.headers.agentMissing": "서브에이전트 참조를 찾지 못했습니다.",
		"session.tools.headers.agentShutdown": "서브에이전트가 최종 메시지를 내지 않고 종료되었습니다.",
		"session.tools.headers.askQuestion": "사용자에게 질문",
		"session.tools.headers.createGoal": "목표 생성",
		"session.tools.headers.createTask": "작업 생성",
		"session.tools.headers.edit": "편집",
		"session.tools.headers.generatedImage": "생성된 이미지",
		"session.tools.headers.getGoal": "목표 조회",
		"session.tools.headers.getTask": "작업 조회",
		"session.tools.headers.grep": "Grep",
		"session.tools.headers.image": "이미지",
		"session.tools.headers.imageGeneration": "이미지 생성",
		"session.tools.headers.listAgents": "에이전트 목록",
		"session.tools.headers.listFiles": "파일 목록",
		"session.tools.headers.listMcpResources": "MCP 리소스 목록",
		"session.tools.headers.listMcpResourceTemplates": "MCP 리소스 템플릿 목록",
		"session.tools.headers.listTasks": "작업 목록",
		"session.tools.headers.monitor": "모니터링",
		"session.tools.headers.read": "읽기",
		"session.tools.headers.readMcpResource": "MCP 리소스 읽기",
		"session.tools.headers.requestInput": "사용자 입력 요청",
		"session.tools.headers.runCode": "코드 실행",
		"session.tools.headers.searchTools": "도구 검색",
		"session.tools.headers.shell": "셸",
		"session.tools.headers.sleep": "대기",
		"session.tools.headers.sleepDuration": "{duration} 동안 대기",
		"session.tools.headers.spawnAgent": "에이전트 생성",
		"session.tools.headers.stopTask": "작업 정지",
		"session.tools.headers.task": "작업",
		"session.tools.headers.taskOutput": "작업 출력",
		"session.tools.headers.todo": "할 일",
		"session.tools.headers.updateGoal": "목표 업데이트",
		"session.tools.headers.updateTask": "작업 업데이트",
		"session.tools.headers.waitAgent": "에이전트 대기",
		"session.tools.headers.web": "웹",
		"session.tools.headers.webFetch": "웹 가져오기",
		"session.tools.headers.webSearch": "웹 검색",
		"session.tools.headers.write": "쓰기",
		"session.tools.image.generatedName": "생성된 이미지",
		"session.tools.image.name": "이미지",
		"session.tools.image.opaque": "투명 배경: 아니요",
		"session.tools.image.prompt": "이미지 프롬프트",
		"session.tools.image.transparent": "투명 배경: 예",
		"session.tools.lineRange": "{start}–{end}행",
		"session.tools.listFiles": "파일 목록",
		"session.tools.monitor.noEvents": "(이벤트 없음)",
		"session.tools.monitor.waiting": "모니터 이벤트를 기다리는 중…",
		"session.tools.repl.error": "오류",
		"session.tools.repl.logs": "로그",
		"session.tools.repl.value": "값",
		"session.tools.noInput": "입력 매개변수 없음",
		"session.tools.noResult": "사용 가능한 결과 없음",
		"session.tools.openWorkflow": "이 워크플로 실행 열기",
		"session.tools.patch.notParseable": "패치 봉투를 아직 파싱할 수 없습니다.",
		"session.tools.patch.pendingDeletion": "파일 삭제 — 내용을 아직 불러오지 않았습니다.",
		"session.tools.patch.viewInFiles": "파일 탭에서 보기",
		"session.tools.proposedPlan": "제안된 계획",
		"session.tools.read": "읽기",
		"session.tools.refreshError": "새로 고치지 못했습니다: {error}",
		"session.tools.resultError": "결과를 불러오는 중 오류가 발생했습니다: {error}",
		"session.tools.resultLabel": "결과",
		"session.tools.resultLoading": "결과를 불러오는 중...",
		"session.tools.resultPending": "아직 결과가 없습니다. 잠시 후 다시 확인합니다...",
		"session.tools.runningFor": "{duration} 동안 실행 중",
		"session.tools.shell": "셸",
		"session.tools.subagent": "서브에이전트: {name}",
		"session.tools.taskCount": "{count}개 작업",
		"session.tools.taskList": "작업 목록:",
		"session.tools.thinking": "사고",
		"session.tools.tool": "도구",
		"session.tools.verbs.agent": "에이전트에 위임하는 중",
		"session.tools.verbs.editing": "편집하는 중",
		"session.tools.verbs.exploring": "탐색하는 중",
		"session.tools.verbs.fetching": "가져오는 중",
		"session.tools.verbs.generatingImage": "이미지를 생성하는 중",
		"session.tools.verbs.mcp": "MCP 사용 중 ({server})",
		"session.tools.verbs.planning": "계획하는 중",
		"session.tools.verbs.reading": "읽는 중",
		"session.tools.verbs.running": "실행하는 중",
		"session.tools.verbs.searching": "검색하는 중",
		"session.tools.verbs.shell": "명령을 실행하는 중",
		"session.tools.verbs.sleeping": "대기하는 중",
		"session.tools.verbs.using": "{tool} 사용 중",
		"session.tools.verbs.usingSkill": "스킬을 사용하는 중",
		"session.tools.verbs.viewing": "보는 중",
		"session.tools.verbs.writing": "작성하는 중",
		"session.tools.viewAgent": "에이전트 보기",
		"session.tools.viewInFiles": "파일 탭에서 보기",
		"session.tools.viewWorkflow": "워크플로 보기",
		"session.tools.web.click": "클릭",
		"session.tools.web.finance": "금융",
		"session.tools.web.find": "찾기",
		"session.tools.web.imageSearch": "이미지 검색",
		"session.tools.web.linkReference": "{reference} · 링크 {id}",
		"session.tools.web.open": "열기",
		"session.tools.web.pageReference": "{reference} · {page}페이지",
		"session.tools.web.screenshot": "스크린샷",
		"session.tools.web.search": "검색",
		"session.tools.web.sports": "스포츠",
		"session.tools.web.time": "시간",
		"session.tools.web.weather": "날씨",
		"session.tools.workingDirectory": "cwd",
		"session.working.activities": "{provider}이(가) {activities}",
		"session.working.providerLabel": "{provider}이(가) {label}",
		"session.working.starting": "{provider}이(가) 시작 중입니다",
		"session.working.thinking": "{provider}이(가) 사고 중입니다",
		"session.working.waitingAnswer": "{provider}이(가) 응답을 기다리고 있습니다",
		"session.working.waitingApproval": "{provider}이(가) 승인을 기다리고 있습니다",
		"session.working.waitingInput": "{provider}이(가) 입력을 기다리고 있습니다",
		"session.worktree.tooltip": "이 세션은 Git 워크트리에서 실행됩니다",
		"settings.about.changelog": "변경 사항",
		"settings.about.currentVersion": "TwiCC v{version}",
		"settings.about.devBadge": "[dev]",
		"settings.about.sponsor": "후원",
		"settings.about.updateAvailable": "v{version} 사용 가능 · 업데이트 방법",
		"settings.editor.display.label": "표시",
		"settings.editor.display.sideBySide": "Diff 나란히 보기",
		"settings.general.colorScheme.dark": "어둡게",
		"settings.general.colorScheme.label": "색상 테마",
		"settings.general.colorScheme.light": "밝게",
		"settings.general.colorScheme.system": "시스템",
		"settings.general.externalAddress.hint": "기기에서 TwiCC에 접속할 때 사용하는 주소입니다. 세션으로 돌아가는 링크(예: 알림)를 만드는 데 쓰입니다. 비워 두면 해당 링크를 만들지 않습니다.",
		"settings.general.externalAddress.label": "외부 주소",
		"settings.general.fontSize.label": "글꼴 크기 ({size}px)",
		"settings.general.keepRailVisible.label": "사이드바를 닫아도 아이콘 바를 계속 표시",
		"settings.general.railRecents.label": "아이콘 바에 최근 프로젝트와 워크스페이스 표시",
		"settings.general.language.hint": "이 브라우저에 즉시 적용됩니다. 다른 기기는 각자의 언어를 사용합니다.",
		"settings.general.language.label": "언어",
		"settings.general.reduceEffects.hint": "애니메이션, 유리 흐림 효과 등 부하가 큰 효과를 끕니다. 느린 기기에서 유용합니다. 이 기기에만 적용됩니다.",
		"settings.general.reduceEffects.label": "효과 줄이기",
		"settings.general.showChatTitleStats.label": "채팅 제목 통계 표시",
		"settings.general.showCosts.label": "비용 표시",
		"settings.general.sortProjectsAlphabetically.hint": "최근 활동 순 대신 이름 가나다순으로 정렬합니다. 홈 페이지의 프로젝트 목록과 프로젝트 선택기에 적용됩니다. 아이콘 바의 최근 프로젝트는 활동 순으로 유지됩니다.",
		"settings.general.sortProjectsAlphabetically.label": "프로젝트 순서",
		"settings.general.sortProjectsAlphabetically.switch": "프로젝트 가나다순 정렬",
		"settings.general.telemetry.collectionLink": "수집 항목",
		"settings.general.telemetry.hint": "익명 사용 통계입니다. 카운터만 수집하며 내용, 메시지, 제목, 경로는 수집하지 않습니다.",
		"settings.general.telemetry.label": "익명 텔레메트리",
		"settings.general.telemetry.resetError": "텔레메트리 인스턴스 ID를 초기화하지 못했습니다",
		"settings.general.telemetry.resetInstanceId": "인스턴스 ID 초기화",
		"settings.general.telemetry.resetSuccess": "텔레메트리 인스턴스 ID를 초기화했습니다",
		"settings.general.telemetry.viewPayload": "마지막 payload 보기",
		"settings.general.timeDisplay.absolute": "시각",
		"settings.general.timeDisplay.label": "시간 표시",
		"settings.general.timeDisplay.relativeNarrow": "상대 시간 (좁게)",
		"settings.general.timeDisplay.relativeShort": "상대 시간 (짧게)",
		"settings.general.worktreeDirectory.errors.malformed": "템플릿 형식이 잘못되었습니다. 짝이 맞지 않는 {openBrace} 또는 {closeBrace} 중괄호를 확인하세요.",
		"settings.general.worktreeDirectory.errors.unknown": "알 수 없는 플레이스홀더: {placeholders}. 사용 가능: {allowed}.",
		"settings.general.worktreeDirectory.hint": "새 Git 워크트리의 기본 디렉터리 템플릿입니다. 워크트리를 만들 때 경로를 미리 채웁니다({relative} 사용 가능). 플레이스홀더: {gitRoot}(프로젝트의 Git 루트), {projectName}(이름, 이름이 없으면 폴더 이름), {projectBasedir}(폴더 이름). 예: {exampleRelative} 또는 {exampleAbsolute}. 프로젝트에서 자체 절대 디렉터리로 재정의할 수 있습니다. 비워 두면 기본값이 없습니다.",
		"settings.general.worktreeDirectory.label": "워크트리 디렉터리 템플릿",
		"settings.help.all": "모든 도움말",
		"settings.help.empty": "아직 사용 가능한 도움말이 없습니다.",
		"settings.help.hint": "기능을 처음 사용할 때 도움말 페이지가 자동으로 열리며,\n            아래 목록에서 언제든 다시 열 수 있습니다. 지금은 몇 개뿐이지만\n            앱이 발전하면서 목록이 늘어납니다.",
		"settings.layouts.manage": "레이아웃 관리…",
		"settings.layouts.saveHint": "세션에서 새 레이아웃을 저장합니다. 패널을 도킹한 뒤 레이아웃 메뉴(탭 바 오른쪽의 {button} 버튼)를 열고 “레이아웃 저장”을 선택하세요.",
		"settings.mcp.actionFailed": "MCP 작업에 실패했습니다.",
		"settings.mcp.loadFailed": "MCP 연결을 불러올 수 없습니다.",
		"settings.models.openrouterDescription": "Cerebras의 Qwen3.8 27B",
		"settings.notifications.android.openSettings": "Android 설정 열기",
		"settings.notifications.android.soundSettings": "소리 및 알림 설정",
		"settings.notifications.android.soundsHint": "소리 설정은 이 설치에 저장된 모든 인스턴스에 적용됩니다.",
		"settings.notifications.android.soundsPreparing": "알림 소리를 준비하는 중…",
		"settings.notifications.android.soundsError": "알림 소리를 준비하지 못했습니다. 준비를 다시 시도할 수 있습니다.",
		"settings.notifications.android.retrySounds": "소리 준비 다시 시도",
		"settings.notifications.attention.label": "에이전트 확인 필요",
		"settings.notifications.browser.blocked": "브라우저 알림 차단됨",
		"settings.notifications.browser.enable": "브라우저 알림 사용",
		"settings.notifications.browser.unsupported": "브라우저 알림을 지원하지 않음",
		"settings.notifications.extraUsage.hint": "\"알림 받기\"를 끄면 기기별·대상별 설정을 건드리지 않고 추가 사용량 알림을 모든 곳(앱 내 토스트, 소리, 브라우저, 푸시 기기)에서 끕니다. 소리나 브라우저 알림을 켜거나 푸시 기기를 추가하면 다시 켜집니다.",
		"settings.notifications.finished.label": "에이전트 작업 완료",
		"settings.notifications.inAppToast": "앱 내 토스트",
		"settings.notifications.peer.hint": "피어가 메시지를 보냈거나 인스턴스가 페어링을 요청했습니다. 둘 다 직접 조치할 때까지 기다리며, 다른 피어 이벤트는 다음 방문 때 확인해도 됩니다.",
		"settings.notifications.peer.label": "피어 확인 필요",
		"settings.notifications.push.appriseUrls": "Apprise URL",
		"settings.notifications.push.hint": "{apprise}를 사용해 이 알림을 외부 서비스(ntfy, Pushover, Telegram, …)로 전달합니다. 예: {example} — {builder}에서 사용하는 서비스에 맞게 만들 수 있습니다.",
		"settings.notifications.push.label": "내 기기로 푸시",
		"settings.notifications.push.missingAddress": "{address}이(가) 설정되어 있지 않아 이 알림에서 세션으로 연결되는 링크가 없습니다. {settings}.",
		"settings.notifications.push.setAddress": "설정 → 기타에서 설정하세요",
		"settings.notifications.push.urlBuilder": "URL 생성기",
		"settings.notifications.sounds.beep": "삐",
		"settings.notifications.sounds.bloop": "블룹",
		"settings.notifications.sounds.chime": "차임",
		"settings.notifications.sounds.knock": "노크",
		"settings.notifications.sounds.none": "소리 없음",
		"settings.notifications.sounds.ping": "핑",
		"settings.notifications.sounds.pop": "팝",
		"settings.notifications.sounds.ripple": "리플",
		"settings.notifications.sounds.signal": "시그널",
		"settings.notifications.sounds.sweep": "스윕",
		"settings.notifications.sounds.tink": "팅",
		"settings.notifications.status.androidLabel": "Android 알림",
		"settings.notifications.status.blocked": "Android 알림이 차단되어 있습니다. Android 설정에서 허용하세요.",
		"settings.notifications.status.browserLabel": "브라우저 알림",
		"settings.notifications.status.error": "Android 알림을 설정하지 못했습니다. 네트워크를 확인하고 다시 시도하세요.",
		"settings.notifications.status.login": "Android 알림을 설정하려면 이 인스턴스에 로그인하세요.",
		"settings.notifications.status.networkError": "네트워크 오류",
		"settings.notifications.status.permission": "아래에서 이벤트를 선택하세요. Android가 필요할 때 알림 권한을 요청합니다.",
		"settings.notifications.status.ready": "브라우저에서 활동하지 않을 때 Android가 선택한 알림을 보냅니다. 백그라운드 음성 모드는 필요하지 않습니다.",
		"settings.notifications.status.registering": "Android 알림을 설정하는 중입니다. 네트워크가 바뀌면 자동으로 다시 시도합니다.",
		"settings.notifications.status.requestFailed": "요청 실패 ({status})",
		"settings.notifications.status.server": "Android 알림에는 최신 버전의 접근 가능한 TwiCC 서버가 필요합니다.",
		"settings.notifications.status.unavailable": "Android 알림을 사용하려면 이 휴대폰에 Google Play Services가 필요합니다.",
		"settings.notifications.targets.add": "대상 추가",
		"settings.notifications.targets.attention": "확인 필요",
		"settings.notifications.targets.awayHint": "\"자리를 비울 때만\"을 켜면 어떤 기기(데스크톱이나 휴대폰)에서든 TwiCC를 사용 중일 때 해당 대상이 조용해집니다. 컴퓨터 앞에 있을 때는 알리지 않으며, 끄면 항상 알립니다.",
		"settings.notifications.targets.awayOnly": "자리를 비울 때만",
		"settings.notifications.targets.extraUsage": "추가 사용량",
		"settings.notifications.targets.finished": "작업 완료",
		"settings.notifications.targets.label": "대상",
		"settings.notifications.targets.namePlaceholder": "이름 (선택)",
		"settings.notifications.targets.peer": "피어",
		"settings.notifications.targets.remove": "이 대상 제거",
		"settings.notifications.targets.test": "테스트",
		"settings.notifications.targets.testHint": "알림은 마지막 테스트가 성공한(녹색 체크) 대상에만 전송됩니다. 녹색 체크는 서비스가 테스트 메시지를 받아들였다는 뜻이므로, 실제로 기기에 도착했는지 확인하세요.",
		"settings.notifications.targets.testTooltip": "이 대상으로 테스트 알림 보내기",
		"settings.notifications.testSound": "소리 테스트",
		"settings.origins.connectionLost": "연결이 끊겼습니다 — 이 변경 사항이 저장되지 않았을 수 있습니다. 다시 연결한 후 확인하세요.",
		"settings.origins.errors.credentials": "주소에 사용자 이름이나 비밀번호를 포함할 수 없습니다.",
		"settings.origins.errors.invalid": "경로, 쿼리, 프래그먼트가 없는 호스트 이름이나 HTTP(S) 오리진을 입력하세요.",
		"settings.origins.errors.locationHostname": "공유 호스트는 이 앱과 다른 호스트 이름이어야 합니다.",
		"settings.origins.errors.peerExternal": "피어 주소와 외부 주소는 같은 오리진을 쓰거나 서로 다른 authority를 사용해야 합니다.",
		"settings.origins.errors.scheme": "주소는 HTTP 또는 HTTPS를 사용해야 합니다.",
		"settings.origins.errors.shareExternal": "공유 호스트는 외부 주소와 다른 호스트 이름을 사용해야 합니다.",
		"settings.origins.errors.sharePeer": "공유 호스트는 피어 주소와 다른 호스트 이름을 사용해야 합니다.",
		"settings.origins.errors.stored": "저장된 주소가 올바르지 않습니다. 주소를 바꾼 후 다시 적용하세요.",
		"settings.origins.notConnected": "서버에 연결되어 있지 않습니다 — 다시 시도하세요.",
		"settings.origins.plainHttp": "일반 HTTP — 토큰이 암호화되지 않은 채 전송됩니다. HTTPS를 강력히 권장합니다.",
		"settings.peers.address.changeWarning": "이 주소를 변경하면 활성 피어 관계가 비활성화되고 해당 자격 증명이 지워집니다. 각 피어를 직접 다시 연결해야 합니다.",
		"settings.peers.address.hint": "피어에게 알리는 내 주소입니다. 비워 두면 피어 메시징이 비활성화됩니다. 외부 주소와 다른 주소를 쓰면 피어 트래픽만 처리하고, 같은 주소를 쓰면 그 주소로 앱 전체에 접근할 수 있습니다. HTTPS를 강력히 권장합니다. 호스트는 머신 간에 접근 가능해야 합니다. 터널 수준 접근 게이트(예: 이메일이나 Google 계정을 요구하는 Cloudflare Access)가 있으면 피어 호출이 차단되므로, 실제로 공개된 호스트 이름을 사용하세요.",
		"settings.peers.address.label": "내 주소",
		"settings.peers.address.useExternalAddress": "설정 → 기타의 외부 주소 사용",
		"settings.peers.manage": "피어 관리",
		"settings.peers.name.hint": "페어링 요청 시 상대가 누가 요청하는지 알 수 있도록 피어에게 표시됩니다. 비워 두면 주소의 호스트 이름을 사용합니다.",
		"settings.peers.name.label": "내 이름",
		"settings.peers.name.placeholder": "예: Stephane (노트북)",
		"settings.peers.openInbox": "받은편지함 열기",
		"settings.presets.add": "프리셋 추가",
		"settings.presets.addTitle": "프리셋 추가",
		"settings.presets.agent": "에이전트",
		"settings.presets.allDefault": "모두 기본값",
		"settings.presets.default": "기본",
		"settings.presets.dialogTitle": "{provider} 설정 프리셋",
		"settings.presets.duplicate": "복제",
		"settings.presets.duplicateName": "이 이름의 프리셋이 이미 있습니다",
		"settings.presets.editTitle": "프리셋 편집",
		"settings.presets.empty": "아직 프리셋이 없습니다. 하나를 추가해 시작하세요.",
		"settings.presets.forceTo": "강제 적용:",
		"settings.presets.hint": "세션에 빠르게 적용할 {provider} 설정 묶음을 정의합니다",
		"settings.presets.label": "프리셋",
		"settings.presets.manage": "프리셋 관리…",
		"settings.presets.mandatory": "(필수)",
		"settings.presets.nameLabel": "이름 {mandatory}",
		"settings.presets.nameRequired": "이름은 필수입니다",
		"settings.presets.reservedName": "\"{name}\"은(는) 예약된 이름이라 사용할 수 없습니다",
		"settings.providers.approvalTimeout.action.approve": "승인",
		"settings.providers.approvalTimeout.action.approveDescription": "작업이 실행됩니다. 공급자가 위험할 수 있다고 판단한 경우입니다.",
		"settings.providers.approvalTimeout.action.deny": "거부",
		"settings.providers.approvalTimeout.action.denyDescription": "에이전트가 거절을 받고 다른 방법으로 계속합니다.",
		"settings.providers.approvalTimeout.action.wait": "대기",
		"settings.providers.approvalTimeout.action.waitDescription": "응답이 올 때까지 시간 제한 없이 기다립니다.",
		"settings.providers.approvalTimeout.delay.label": "경과 후",
		"settings.providers.approvalTimeout.delayHours": "{count}시간",
		"settings.providers.approvalTimeout.delayMinutes": "{count}분",
		"settings.providers.approvalTimeout.delaySeconds": "{count}초",
		"settings.providers.approvalTimeout.help": "권한 우회 모드에서 Claude가 묻는 위험한 작업과 YOLO 모드의 Codex에 적용됩니다. 질문은 항상 응답을 기다립니다.",
		"settings.providers.approvalTimeout.label": "승인 요청에 응답이 없을 때",
		"settings.providers.defaultProvider.label": "새 세션의 기본 공급자",
		"settings.providers.disableActiveReason": "비활성화할 수 없습니다: 진행 중인 세션이 있습니다.",
		"settings.providers.disableLastReason": "비활성화할 수 없습니다: 공급자 하나 이상은 활성 상태여야 합니다.",
		"settings.providers.enabled.hint": "공급자를 비활성화하면 해당 공급자의 모든 백그라운드 작업이 정지되고, 새 세션 생성과 기존 세션 이름 변경이 차단되며, 설정 섹션이 숨겨집니다. 기존 세션은 계속 읽을 수 있습니다.",
		"settings.providers.enabled.label": "활성 공급자",
		"settings.providers.modelEffortPicker": "모델 및 추론 강도 선택기",
		"settings.providers.orchestration.enabled": "오케스트레이션에서 사용",
		"settings.providers.orchestration.hint": "끄면 에이전트가 세션을 오케스트레이션할 때 {provider}을(를) 스스로 선택하지 않습니다. 그래도 에이전트에게 직접 사용을 요청할 수 있습니다.",
		"settings.providers.orchestration.label": "오케스트레이션",
		"settings.providers.orchestration.lastProvider": "오케스트레이션에는 공급자 하나 이상이 활성 상태여야 합니다.",
		"settings.providers.permissions.default": "기본 권한 모드",
		"settings.providers.permissions.unavailable": "{label} (사용 불가)",
		"settings.providers.permissions.untrusted": "기본 권한 모드 (신뢰하지 않는 프로젝트)",
		"settings.home.arrangeHint": "사용자 지정 홈의 모듈을 배치하려면 홈 페이지에서 그 홈을 표시하고 편집을 선택하십시오.",
		"settings.home.defaultAlwaysVisible": "기본 홈은 항상 사용할 수 있습니다.",
		"settings.home.defaultHome": "기본 홈",
		"settings.home.defaultHomeHint": "홈 페이지를 열 때 표시되는 홈입니다.",
		"settings.home.deleteConfirm": "이 홈을 삭제할까요? 되돌릴 수 없습니다.",
		"settings.home.homes": "사용 가능한 홈",
		"settings.home.homesHint": "홈 메뉴에는 표시한 홈이 이 순서대로 나옵니다. 공식 홈은 읽기 전용이므로 바꾸려면 복사하십시오.",
		"settings.home.intro": "홈 페이지에는 한 번에 홈 하나가 표시되며, 모듈이 그리드에 놓입니다. 홈 페이지 위쪽 메뉴에서 홈을 선택하십시오.",
		"settings.home.official": "공식",
		"settings.home.visible": "표시",
		"settings.sections.editor": "편집기",
		"settings.sections.externalMcp": "외부 MCP",
		"settings.sections.display": "표시",
		"settings.sections.help": "도움말",
		"settings.sections.home": "홈",
		"settings.sections.layouts": "레이아웃",
		"settings.sections.mcp": "MCP",
		"settings.sections.notifications": "알림",
		"settings.sections.peers": "피어",
		"settings.sections.projectless": "프로젝트 없는 세션",
		"settings.sections.other": "기타",
		"settings.sections.providers": "공급자",
		"settings.sections.providerSettings": "{provider} 설정",
		"settings.sections.providerUsage": "공급자 할당량/사용량",
		"settings.sections.sharing": "공유",
		"settings.sections.shortcuts": "단축키",
		"settings.sections.summaries": "요약",
		"settings.sections.terminal": "터미널",
		"settings.sections.textToSpeech": "음성 읽기",
		"settings.sections.tips": "팁",
		"settings.sections.titles": "제목",
		"settings.sections.titleSuggestion": "제목 제안",
		"settings.sections.usage": "사용량",
		"settings.projectless.intro": "프로젝트 없는 세션은 프로젝트를 고르지 않고 시작합니다. 간단한 질문이나 테스트, 일회성 작업에 사용하십시오. 이런 세션은 모두 “프로젝트 없는 세션” 아래에 모입니다. 나중에 세션을 프로젝트로 옮길 수 있습니다.",
		"settings.projectless.trustByDefault.label": "프로젝트 없는 새 세션 신뢰",
		"settings.projectless.trustByDefault.hint": "새 세션에 적용됩니다. 기존 세션은 세션 메뉴의 신뢰…를 사용하십시오.",
		"settings.projectless.inAllProjects.label": "“모든 프로젝트”에 프로젝트 없는 세션 포함",
		"settings.projectless.inAllProjects.hint": "사이드바에서 “모든 프로젝트” 필터를 선택했을 때의 세션 목록에 적용됩니다.",
		"settings.sessions.autoUnpinOnArchive.label": "보관 시 자동 고정 해제",
		"settings.sessions.cache.hint": "빠른 전환을 위해 메모리에 유지하는 세션 수입니다.",
		"settings.sessions.cache.label": "세션 캐시 ({count})",
		"settings.sessions.compactList.label": "세션 목록 간략히",
		"settings.sessions.diffs.autoOpenEdits": "편집 자동 열기",
		"settings.sessions.diffs.label": "Diff",
		"settings.sessions.diffs.sideBySide": "나란히 보기",
		"settings.sessions.displayMode.conversation": "대화",
		"settings.sessions.displayMode.detailed": "상세",
		"settings.sessions.groups.conversation": "대화",
		"settings.sessions.groups.list": "세션 목록",
		"settings.sessions.groups.management": "세션 관리",
		"settings.sessions.displayMode.label": "표시 모드",
		"settings.sessions.displayMode.simplified": "간단히",
		"settings.sessions.timestamps.label": "메시지 타임스탬프",
		"settings.sessions.timestamps.showTime": "각 메시지 블록 아래에 시간 표시",
		"settings.sharing.agentPermissions.artifactShares": "아티팩트 공유",
		"settings.sharing.agentPermissions.artifactSharesHint": "에이전트가 자신의 생성 하위 트리에 속한 대상을 아티팩트 공유로 만들고, 같은 하위 트리에 있는 에이전트가 만든 아티팩트 공유를 관리할 수 있습니다. 켜면 에이전트가 사용자가 만든 링크를 포함한 모든 기존 아티팩트 공유를 해지할 수 있고, 사용자나 다른 에이전트가 만든 링크를 포함한 모든 기존 아티팩트 공유의 URL을 읽을 수 있습니다.",
		"settings.sharing.agentPermissions.label": "에이전트 공유",
		"settings.sharing.agentPermissions.sessionShares": "세션 공유",
		"settings.sharing.agentPermissions.sessionSharesHint": "에이전트가 자신의 생성 하위 트리에 속한 대상을 세션 공유로 만들고, 같은 하위 트리에 있는 에이전트가 만든 세션 공유를 관리할 수 있습니다. 켜면 에이전트가 사용자가 만든 링크를 포함한 모든 기존 세션 공유를 해지할 수 있고, 사용자나 다른 에이전트가 만든 링크를 포함한 모든 기존 세션 공유의 URL을 읽을 수 있습니다.",
		"settings.sharing.host.hint": "전용 공유 호스트입니다. 이 앱과 다른 호스트 이름으로 같은 포트를 가리켜야 합니다(예: 두 번째 터널 호스트 이름). 공유 링크를 만들려면 필요하며, 같은 호스트 이름의 다른 포트로는 충분하지 않습니다. 비워 두면 공유가 비활성화됩니다.",
		"settings.sharing.host.label": "공유 호스트",
		"settings.sharing.manageLinks": "공유 링크",
		"settings.shortcuts.agentSettings": "에이전트 설정 popover 열기 / 닫기",
		"settings.shortcuts.commandActivation": "{command} (입력 시작 시 — {providers})",
		"settings.shortcuts.copy": "선택한 텍스트 복사",
		"settings.shortcuts.copyInsteadSignal": "선택한 텍스트 복사 (SIGINT 대신)",
		"settings.shortcuts.displayedSwitcher": "동일하지만 사이드바에 현재 표시된 세션을 대상으로 합니다 (열린 상태에서 Shift를 눌러 두 소스 전환)",
		"settings.shortcuts.emergencyStop": "실행 중인 프로세스 비상 정지",
		"settings.shortcuts.eof": "EOF 보내기 / 연결 끊기",
		"settings.shortcuts.findSession": "현재 세션에서 찾기",
		"settings.shortcuts.focusInput": "메시지 입력창에 포커스 — 대기 중인 요청이 열려 있으면 해당 요청으로 (어느 세션 탭에서든)",
		"settings.shortcuts.goInput": "메시지 입력창으로 이동 (채팅 탭)",
		"settings.shortcuts.goPending": "열려 있는 대기 중 요청으로 이동 (채팅 탭)",
		"settings.shortcuts.groups.editor": "파일 / Git 편집기",
		"settings.shortcuts.groups.global": "전역",
		"settings.shortcuts.groups.layout": "세션 레이아웃",
		"settings.shortcuts.groups.pending": "대기 중 요청 (승인 / 질문)",
		"settings.shortcuts.groups.projectTabs": "프로젝트 홈 탭",
		"settings.shortcuts.groups.search": "세션 내 검색",
		"settings.shortcuts.groups.sessionChat": "세션 채팅",
		"settings.shortcuts.groups.sessionTabs": "세션 탭",
		"settings.shortcuts.groups.terminalTabs": "터미널 탭",
		"settings.shortcuts.groups.workflowTabs": "워크플로 실행 탭",
		"settings.shortcuts.hardKill": "실행 중인 프로세스 강제 종료 — 유예 시간도 확인도 없습니다 (정지 버튼을 Shift-클릭하거나, 정지 중에 다시 클릭)",
		"settings.shortcuts.historyFirstLine": "메시지 기록 (커서가 첫 줄일 때)",
		"settings.shortcuts.historyStart": "메시지 기록 (입력 맨 앞에서)",
		"settings.shortcuts.insertFile": "파일 경로 삽입 (공백 뒤나 맨 앞에서)",
		"settings.shortcuts.jumpProjectTab": "탭으로 이동 (타임라인, 통계, 파일, Git, 터미널)",
		"settings.shortcuts.jumpSessionTab": "탭으로 이동 (채팅, 파일, Git, 터미널, 작업, 계획, 아티팩트, 오케스트레이션, 워크플로, 브라우저)",
		"settings.shortcuts.jumpTerminalTab": "터미널 탭 N으로 이동",
		"settings.shortcuts.jumpWorkflowTab": "워크플로 실행 탭 N으로 이동",
		"settings.shortcuts.lastTab": "마지막으로 본 탭",
		"settings.shortcuts.lastTerminal": "마지막으로 본 터미널 탭",
		"settings.shortcuts.lastWorkflow": "마지막으로 본 워크플로 실행 탭",
		"settings.shortcuts.maximize": "포커스된 페인(채팅 또는 도킹된 도구 패널) 최대화 — 다시 누르면 원래대로 돌아갑니다",
		"settings.shortcuts.minimize": "포커스된 도킹 패널을 거터로 최소화",
		"settings.shortcuts.nextMatch": "다음 일치 항목 (포커스 없이도 동작)",
		"settings.shortcuts.notDisableable": "터미널에서 처리하므로 비활성화할 수 없습니다",
		"settings.shortcuts.openPalette": "명령 팔레트 열기",
		"settings.shortcuts.openSearch": "전체 텍스트 검색 열기",
		"settings.shortcuts.previousMatch": "이전 일치 항목 (포커스 없이도 동작)",
		"settings.shortcuts.previousNextTab": "이전 / 다음 탭",
		"settings.shortcuts.previousNextTerminal": "이전 / 다음 터미널 탭",
		"settings.shortcuts.previousNextWorkflow": "이전 / 다음 워크플로 실행 탭",
		"settings.shortcuts.recentSwitcher": "최근 세션 간 전환 — Ctrl을 누른 채 Tab 위 키(또는 ↑/↓)를 눌러 순환하고, 떼면 전환합니다",
		"settings.shortcuts.send": "메시지 보내기",
		"settings.shortcuts.submitPending": "양식 제출 — 승인 (편집 모드에서는 \"변경 사항과 함께 승인\", 질문에서는 제출). 포커스가 거부 / 턴 취소 버튼에 있으면 그 동작을 보냅니다.",
		"settings.shortcuts.title": "키보드 단축키",
		"settings.shortcuts.toggleEdit": "현재 파일의 편집 모드 켜기/끄기",
		"settings.shortcuts.toggleLabel": "이 단축키 사용",
		"settings.shortcuts.toggleSidebar": "사이드바 켜기/끄기",
		"settings.shortcuts.tripleEscape": "Esc 세 번 빠르게",
		"settings.speech.adaptationFallback": "{text} · {engine} 실패 ({reason})",
		"settings.speech.adaptedBy": "{engine}에서 변환",
		"settings.speech.adaptReason.empty": "모델이 텍스트를 반환하지 않았습니다",
		"settings.speech.adaptReason.failed": "모델이 실패했습니다",
		"settings.speech.adaptReason.no_provider": "실행 중인 Claude 또는 Codex 공급자가 없습니다",
		"settings.speech.adaptReason.off": "옵션이 꺼져 있습니다",
		"settings.speech.adaptReason.refused": "호출이 거절되었으니 키와 크레딧을 확인하십시오",
		"settings.speech.adaptReason.stalled": "모델이 제때 응답하지 않았습니다",
		"settings.speech.audioLength": "오디오 {length}",
		"settings.speech.characters": "{count}자",
		"settings.speech.copy": "{name} (복사본)",
		"settings.speech.costPerCharacters": "{value}¢ / 1k자",
		"settings.speech.costPerMinute": "{value}¢ / 분",
		"settings.speech.firstAudio": "첫 오디오 {value} s",
		"settings.speech.firstAudioDelay": "첫 오디오까지 {time} s",
		"settings.speech.firstPartNote": "스트리밍 없음: 첫 부분이 생성되면 오디오가 시작됩니다.",
		"settings.speech.firstText": "첫 텍스트 {time} s",
		"settings.speech.free": "무료",
		"settings.speech.generationTime": "{time} s 만에 생성",
		"settings.speech.missingKey": "{model}: 키가 설정되지 않았습니다",
		"settings.speech.noPrice": "정가 정보 없음",
		"settings.speech.noStreaming": "스트리밍 없음",
		"settings.speech.noSummaryEngine": "사용할 수 있는 요약 엔진이 없습니다. Claude 또는 Codex를 활성화하거나, OpenRouter를 설정하고 선택하십시오.",
		"settings.speech.notAdapted": "변환하지 않음: {reason}",
		"settings.speech.notAdaptedEngine": "변환하지 않음: {engine} 실패 ({reason})",
		"settings.speech.notListed": "OpenRouter 목록에 없음",
		"settings.speech.off": "끔",
		"settings.speech.output.path": "파일 경로",
		"settings.speech.output.stream": "오디오 스트림",
		"settings.speech.output.whole": "오디오 전체",
		"settings.speech.parts": "{count}개 부분",
		"settings.speech.priceIn": "{price}/M 입력",
		"settings.speech.priceOut": "{price}/M 출력",
		"settings.speech.pricePending": "가격 확인 중…",
		"settings.speech.priceUnknown": "가격 알 수 없음",
		"settings.speech.providerDisabled": "{model}: {provider}가 비활성화되어 있습니다",
		"settings.speech.scriptName": "스크립트 · {program}",
		"settings.speech.sourceLimit": "이 소스는 OpenRouter 텍스트 한도를 초과했습니다. 요약 생성을 위해 Claude 또는 Codex를 활성화하십시오.",
		"settings.speech.streaming": "스트리밍",
		"settings.speech.streamingFormats": "{formats} 형식으로 스트리밍",
		"settings.speech.streamingNote": "스트리밍: 생성되는 동안 오디오가 시작됩니다.",
		"settings.speech.timePerCharacters": "{value} s / 1k자",
		"settings.speech.unnamedConfig": "이름 없는 구성",
		"settings.speech.unnamedScript": "이름 없는 스크립트",
		"settings.speech.unsupported": "{format}: 이 모델에서 지원하지 않습니다",
		"settings.speech.voiceNotListed": "이 모델의 목록에 없음",
		"settings.speech.wholeNote": "스트리밍 없음: 오디오가 완전히 생성된 뒤 시작됩니다.",
		"settings.status.nextProvider": "다음 공급자로 전환",
		"settings.summaries.hint": "메시지와 선택 영역은 최소 500자 이상이어야 합니다. 요약은 원문의 3분의 1, 최대 140단어를 목표로 합니다.",
		"settings.summaries.model": "요약 모델",
		"settings.summaries.noKey": "OpenRouter를 사용할 수 없습니다. 키가 설정되지 않았습니다.",
		"settings.summaries.noProvider": "활성화된 Claude 또는 Codex 공급자가 없습니다. OpenRouter 키를 설정하거나 공급자를 활성화하십시오.",
		"settings.summaries.storedPreference": "저장된 기본 설정: {preference}. {reason}. 적용 중인 엔진: {engine}. 저장된 기본 설정은 사용 가능해지면 다시 적용됩니다.",
		"settings.summaries.timelineSpeech": "타임라인 음성으로 요약 읽기",
		"settings.summaries.timelineSpeechHint": "기본으로 켜져 있습니다. 끄더라도 수동 요약은 계속 사용할 수 있습니다.",
		"settings.summaries.unavailable": "사용할 수 없음",
		"settings.syncHint": "구름 아이콘이 표시된 섹션과 설정은 모든 기기에서 동기화됩니다.",
		"settings.telemetry.payload.empty": "아직 보낼 내용이 없습니다.",
		"settings.telemetry.payload.lastSent": "마지막 전송 {date}",
		"settings.telemetry.payload.preview": "미리보기 — 아직 전송되지 않음",
		"settings.telemetry.payload.title": "텔레메트리 payload",
		"settings.terminal.config.hint": "TwiCC는 항상 인스턴스마다 전용 소켓에서 tmux를 실행하고, 세션을 만든 뒤 {mouseOff}를 강제로 적용합니다. 이 고정 사항은 프런트엔드에서 선택과 스크롤이 동작하는 데 필요합니다. 설정 파일은 먼저 로드되므로(상태 표시줄, 색상, 바인딩이 적용됨) 세션 수준에서 마우스 옵션이 덮어써집니다. 설정을 무시하려면 비워 두십시오. 새 터미널에만 적용됩니다.",
		"settings.terminal.config.label": "tmux 설정 파일",
		"settings.terminal.config.placeholder": "/path/to/tmux.conf (무시하려면 비워 두십시오)",
		"settings.terminal.copyOnSelect.hint": "켜면 터미널에서 마우스로 텍스트를 선택할 때 자동으로 클립보드에 복사합니다({shortcut}로 붙여넣기). 복사 버튼을 누를 필요가 없고, 선택 영역은 그대로 표시됩니다.",
		"settings.terminal.copyOnSelect.label": "선택 시 복사",
		"settings.terminal.copyOnSelect.primaryClipboardHint": "텍스트는 마우스 \"primary\" 선택 영역(가운데 클릭 붙여넣기)이 아니라 일반 클립보드로 들어갑니다. 브라우저는 primary 선택 영역에 쓸 수 없으므로 가운데 클릭으로는 붙여넣을 수 없습니다.",
		"settings.terminal.optionKey.hint": "켜면 Option 키가 셸 단축키의 Meta 키 역할을 합니다(단어 단위 이동은 {back}/{forward}, 마지막 인자는 {lastArgument}). 하지만 국제 키보드 배열에서 Option으로 입력하는 문자({pipe}, {brace}, {backslash} 등)는 더 이상 입력할 수 없습니다. 기기별로 저장되며, 열려 있는 터미널에 즉시 적용됩니다.",
		"settings.terminal.optionKey.label": "Option 키 (⌥)",
		"settings.terminal.optionKey.useAsMeta": "Meta 키로 사용",
		"settings.terminal.persistence.hint": "에이전트 세션이 보관되면 해당 tmux 세션은 삭제됩니다.",
		"settings.terminal.persistence.label": "영구 세션 (tmux)",
		"settings.textToSpeech.activate": "활성화",
		"settings.textToSpeech.activateTitle": "활성화: 이 구성을 사용해 메시지를 읽습니다",
		"settings.textToSpeech.adapt": "음성용으로 텍스트 변환",
		"settings.textToSpeech.adaptedText": "변환된 텍스트",
		"settings.textToSpeech.adaptHint": "읽기 전에 작은 모델이 메시지를 듣기 좋게 다시 씁니다.",
		"settings.textToSpeech.channels": "채널",
		"settings.textToSpeech.chooseModel": "모델 선택",
		"settings.textToSpeech.chooseModelFirst": "먼저 모델을 선택하십시오.",
		"settings.textToSpeech.chooseVoice": "음성 선택",
		"settings.textToSpeech.command": "명령",
		"settings.textToSpeech.configs": "구성",
		"settings.textToSpeech.deactivate": "비활성화",
		"settings.textToSpeech.deactivateTitle": "활성: 클릭하면 비활성화됩니다",
		"settings.textToSpeech.delete": "이 구성 삭제",
		"settings.textToSpeech.deleteFile": "읽은 뒤 파일 삭제",
		"settings.textToSpeech.duplicate": "복제",
		"settings.textToSpeech.format": "형식",
		"settings.textToSpeech.fullDownload": "전체 오디오를 기다린 뒤 재생",
		"settings.textToSpeech.fullDownloadApp": "이 앱에만 적용됩니다.",
		"settings.textToSpeech.fullDownloadBrowser": "이 브라우저에만 적용됩니다.",
		"settings.textToSpeech.fullDownloadHint": "긴 텍스트를 재생할 때 부분 사이에 끊김이 들리면 사용하십시오. 전체 텍스트가 생성된 뒤 소리가 시작됩니다.",
		"settings.textToSpeech.fullDownloadIos": "이 기기는 항상 전체 오디오를 내려받은 뒤 재생합니다.",
		"settings.textToSpeech.fullDownloadSafari": "Safari는 항상 MP3 오디오를 통째로 내려받습니다.",
		"settings.textToSpeech.fullDownloadUpdateApp": "이 옵션을 사용하려면 Android 앱을 업데이트하십시오.",
		"settings.textToSpeech.guide": "OpenRouter TTS 가이드",
		"settings.textToSpeech.heardQuestion": "제대로 들리셨습니까?",
		"settings.textToSpeech.help": "음성 읽기는 어떻게 동작합니까?",
		"settings.textToSpeech.intro": "OpenRouter 또는 직접 만든 스크립트로 채팅 메시지를 소리 내어 읽습니다. {guide}와 {models}를 참고하십시오. {help}",
		"settings.textToSpeech.keyMissing": "OpenRouter 키가 설정되지 않았습니다. 키를 설정할 때까지 OpenRouter 구성과 OpenRouter 변환은 비활성화됩니다.",
		"settings.textToSpeech.kind.openrouter": "OpenRouter 구성",
		"settings.textToSpeech.kind.script": "스크립트 구성",
		"settings.textToSpeech.lastTest": "마지막 테스트 실행 · {date}",
		"settings.textToSpeech.loadingModels": "OpenRouter 모델 목록을 불러오는 중...",
		"settings.textToSpeech.loadingModelsText": "모델을 불러오는 중...",
		"settings.textToSpeech.loadingVoices": "음성을 불러오는 중...",
		"settings.textToSpeech.maxCharacters": "실행당 최대 글자 수",
		"settings.textToSpeech.modelNotListed": "이 모델은 OpenRouter 목록에 없습니다.",
		"settings.textToSpeech.models": "음성 모델",
		"settings.textToSpeech.modelsFailed": "OpenRouter 모델 목록을 불러오지 못했습니다.",
		"settings.textToSpeech.modelsLoadError": "모델 목록을 불러오지 못했습니다",
		"settings.textToSpeech.newOpenRouter": "새 OpenRouter 구성",
		"settings.textToSpeech.newScript": "새 스크립트 구성",
		"settings.textToSpeech.no": "아니요",
		"settings.textToSpeech.noActiveWarning": "음성 읽기를 사용하려면 구성을 활성화하십시오. 현재 활성화된 구성이 없습니다.",
		"settings.textToSpeech.noMatch": "일치 항목 없음",
		"settings.textToSpeech.noProvider": "활성화된 Claude 또는 Codex 공급자가 없습니다.",
		"settings.textToSpeech.note": "개인 메모",
		"settings.textToSpeech.notePlaceholder": "이 선택에 대한 메모 (선택 사항, 나만 볼 수 있음)",
		"settings.textToSpeech.noVoiceChoice": "이 모델에서 선택할 수 있는 음성이 없습니다.",
		"settings.textToSpeech.otherTestLoading": "다른 테스트를 불러오는 중",
		"settings.textToSpeech.output": "출력",
		"settings.textToSpeech.pricedTestTitle": "마지막 테스트 실행: 1,000자당 비용, 오디오 1분당 비용, 1,000자당 생성 시간, 첫 오디오까지 걸린 시간",
		"settings.textToSpeech.retrying": "다시 시도하는 중...",
		"settings.textToSpeech.sampleRate": "샘플 레이트 (Hz)",
		"settings.textToSpeech.scriptHelp": "텍스트는 명령의 표준 입력으로 전달되고, 오디오(또는 파일 경로)는 표준 출력으로 돌아옵니다. 나머지는 이 섹션 위쪽의 도움말을 참고하십시오.",
		"settings.textToSpeech.scriptTestRequirements": "테스트: 명령, PCM용 샘플 레이트, 테스트 텍스트가 필요합니다",
		"settings.textToSpeech.scriptTestTitle": "마지막 테스트 실행: 1,000자당 생성 시간, 첫 오디오까지 걸린 시간",
		"settings.textToSpeech.stopTest": "테스트 정지",
		"settings.textToSpeech.test": "테스트",
		"settings.textToSpeech.testConfig": "이 구성 테스트",
		"settings.textToSpeech.testRequirements": "테스트: 키, 모델, 테스트 텍스트가 필요합니다",
		"settings.textToSpeech.testText": "테스트 텍스트",
		"settings.textToSpeech.validated": "검증됨",
		"settings.textToSpeech.validatedHint": "검증됨: 테스트하고 확인했습니다",
		"settings.textToSpeech.validateFirst": "먼저 이 구성을 테스트하고 확인하십시오",
		"settings.textToSpeech.viewModel": "OpenRouter에서 보기",
		"settings.textToSpeech.voice": "음성",
		"settings.textToSpeech.voicesLoadError": "음성 목록을 불러오지 못했습니다.",
		"settings.textToSpeech.wholeText": "한 번에 전체 텍스트",
		"settings.textToSpeech.yes": "예",
		"settings.textToSpeech.yesActivate": "예, 활성화",
		"settings.tips.all": "모든 팁",
		"settings.tips.autoDisplay": "팁 자동 표시",
		"settings.tips.empty": "아직 사용할 수 있는 팁이 없습니다.",
		"settings.tips.manualHint": "팁은 아래 목록에서 클릭할 때만 표시됩니다.",
		"settings.tips.notSeen": "아직 확인하지 않음",
		"settings.tips.reset": "초기화",
		"settings.tips.resetAll": "확인한 팁 모두 초기화",
		"settings.tips.resetHint": "모든 팁을 보지 않은 상태로 표시합니다. 다음 주기에 다시 나타날 수 있습니다.",
		"settings.tips.resetSeen": "확인한 팁 초기화",
		"settings.tips.seen": "확인함",
		"settings.tips.seenAt": "{time}에 확인",
		"settings.titles.generation.label": "제목 제안 생성",
		"settings.titles.generation.hint": "이름 변경 대화상자에서 제목을 제안합니다.",
		"settings.titles.automaticTitles": "새 세션 제목 자동 지정",
		"settings.titles.automaticTitlesHint": "이름 변경 대화상자를 열지 않고 첫 메시지에서 제목을 정해 적용합니다.",
		"settings.titles.automaticUpdates": "자동 제목 최신 상태 유지",
		"settings.titles.automaticUpdatesHint": "대화가 진행되는 동안 제목을 계속 다듬습니다. 직접 저장한 제목은 바뀌지 않습니다.",
		"settings.titles.model.disabledProviderHint": "선택은 그대로 유지되며, 해당 공급자를 다시 활성화하면 곧바로 적용됩니다.",
		"settings.titles.model.fallbackHint": "선택한 모델을 사용할 수 없을 때(비활성화, 할당량 초과, 오류) TwiCC는 다른 모델이 있으면 그 모델로 제목을 생성합니다.",
		"settings.titles.model.followProvider": "세션 공급자 따르기",
		"settings.titles.model.keyMissing": "OpenRouter 키가 설정되지 않음",
		"settings.titles.model.openRouterSetupHint": "선택은 그대로 유지되며, OpenRouter 키를 설정하고 TwiCC를 다시 시작하면 다시 적용됩니다.",
		"settings.titles.model.providerDisabled": "{provider}가 비활성화되어 있습니다.",
		"settings.titles.model.providerFallbackHint": "선택한 공급자를 사용할 수 없을 때(비활성화, 할당량 초과, 오류) TwiCC는 다른 공급자가 활성화되어 있으면 그 공급자로 제목을 생성합니다.",
		"settings.titles.model.unavailable": "{model}: {reason}",
		"settings.titles.systemPrompt.hint": "{placeholder}를 플레이스홀더로 사용합니다. 저장하려면 {apply}를 누르십시오.",
		"settings.titles.systemPrompt.label": "시스템 프롬프트",
		"settings.trigger.label": "설정",
		"settings.trigger.tooltip": "설정 켜기/끄기",
		"settings.updates.fallbackInstructions": "TwiCC를 정지한 뒤 설치에 사용한 패키지 관리자로 업데이트하고, 다시 시작하십시오.",
		"settings.usage.dumpFile.helpDescription": "TwiCC가 사용량 데이터를 가져올 때마다 원시 API 응답을 JSON 파일로 저장합니다. 추가 API 호출 없이 다른 도구와 데이터를 공유하려면 유용합니다.",
		"settings.usage.dumpFile.helpTitle": "*** dump 모드 안내",
		"settings.usage.dumpFile.label": "사용량을 파일로 dump***",
		"settings.usage.extraQuota.label": "추가 사용량 할당량 표시",
		"settings.usage.extraQuota.onlyWhenNeeded": "필요할 때만",
		"settings.usage.extraUsageNotification.hint": "공급자가 잠잠하던 기간이 지나 추가 사용량 크레딧을 다시 쓰기 시작하면 알려 줍니다. 소리, 브라우저, 푸시 기기 옵션은 {notificationsLink} 탭을 참고하십시오.",
		"settings.usage.extraUsageNotification.label": "추가 사용량이 시작될 때",
		"settings.usage.extraUsageNotification.notify": "알림 받기",
		"settings.usage.filePath.hint": "경로를 확인하고 저장하려면 적용 또는 Enter를 누르십시오.",
		"settings.usage.fiveHourQuota.hide": "숨기기",
		"settings.usage.fiveHourQuota.hint": "요금제에 따라 5시간 사용량 할당량이 없을 수 있습니다. 해당한다면 이 항목을 숨길 수 있습니다.",
		"settings.usage.fiveHourQuota.label": "5시간 사용량 할당량",
		"settings.usage.history.burnLastDay": "소모 속도 (최근 24시간)",
		"settings.usage.history.burnLastHalfDay": "소모 속도 (최근 12시간)",
		"settings.usage.history.burnLastHalfHour": "소모 속도 (최근 30분)",
		"settings.usage.history.burnLastHour": "소모 속도 (최근 1시간)",
		"settings.usage.history.burnRate": "소모 속도",
		"settings.usage.history.elapsed": "경과 시간",
		"settings.usage.history.fetchError": "사용량 기록을 가져오지 못했습니다",
		"settings.usage.history.fiveHourQuota": "5시간 할당량",
		"settings.usage.history.loadError": "사용량 기록을 불러오지 못했습니다",
		"settings.usage.history.loading": "사용량 기록을 불러오는 중…",
		"settings.usage.history.noData": "이 기간에 사용할 수 있는 데이터가 없습니다",
		"settings.usage.history.ranges.oneDay": "1일",
		"settings.usage.history.ranges.oneMonth": "1개월",
		"settings.usage.history.ranges.oneWeek": "1주",
		"settings.usage.history.ranges.oneYear": "1년",
		"settings.usage.history.ranges.sixHours": "6시간",
		"settings.usage.history.ranges.sixMonths": "6개월",
		"settings.usage.history.ranges.threeDays": "3일",
		"settings.usage.history.ranges.threeMonths": "3개월",
		"settings.usage.history.ranges.twelveHours": "12시간",
		"settings.usage.history.ranges.twoWeeks": "2주",
		"settings.usage.history.sevenDayQuota": "7일 할당량",
		"settings.usage.history.threshold": "100% 임계값",
		"settings.usage.history.title": "사용량 기록",
		"settings.usage.history.utilization": "사용률",
		"settings.usage.history.yAxisMax": "Y축 최댓값 {value}%",
		"settings.usage.readFile.helpDescription": "TwiCC 밖에서 사용량 데이터를 담은 JSON 파일을 이미 관리하고 있다면(보통 공급자 API에 속도 제한이 있을 때) 여기에 경로를 지정하십시오. TwiCC는 API를 직접 호출하는 대신 이 파일에서 읽습니다.",
		"settings.usage.readFile.helpTitle": "** 읽기 모드 안내",
		"settings.usage.readFile.label": "파일에서 사용량 읽기**",
		"settings.usage.wakeUp.helpDescription": "공급자의 5시간 할당량 구간은 첫 요청에서 시작해 5시간 뒤에 초기화되므로, 더 일찍 열면 하루에 더 많은 구간을 쓸 수 있습니다. 시각을 정하면 TwiCC가 매일 그 시각에 아주 작은 테스트 요청을 보내 구간을 미리 시작합니다. 이미 구간이 돌고 있으면 건너뜁니다. 그 시각에 TwiCC가 실행 중일 때만 동작하며, 꺼져 있었다면 따라잡지 않습니다.",
		"settings.usage.wakeUp.helpTitle": "* 할당량 깨우기 안내",
		"settings.usage.wakeUp.label": "할당량 깨우기*",
		"sharing.access.showUserAgent": "클릭하면 전체 user agent를 표시합니다",
		"sharing.actions.reload": "다시 로드",
		"sharing.document.unavailable": "이 문서를 사용할 수 없습니다.",
		"sharing.document.updated": "이 아티팩트가 업데이트되었습니다 — {reload}",
		"sharing.edit.allowedHosts": "방문자가 다음 호스트에 접근할 수 있게 됩니다(이 아티팩트에서 이미 허용됨):",
		"sharing.edit.linkHosts": "방문자가 다음 호스트로의 링크를 열 수 있게 됩니다:",
		"sharing.edit.allowHostFailed": "{host} 허용에 실패했습니다",
		"sharing.edit.artifactWarning": "링크를 가진 사람은 누구나 파일 경로, 명령, 출력을 포함해 이 아티팩트를 그대로 볼 수 있습니다. 가림 처리는 없습니다.",
		"sharing.edit.clear": "지우기",
		"sharing.edit.conversation": "대화",
		"sharing.edit.copyLink": "링크 복사",
		"sharing.edit.createLink": "링크 만들기",
		"sharing.edit.createTitle": "공유 만들기",
		"sharing.edit.dataExportFailed": "{artifactId}의 저장 데이터 내보내기에 실패했습니다. 공유는 마지막으로 완전했던 저장 데이터를 유지합니다.",
		"sharing.edit.debug": "디버그 (원시 JSON)",
		"sharing.edit.defaultTitle": "기본 제목",
		"sharing.edit.editTitle": "공유 편집",
		"sharing.edit.expires": "만료 (선택 사항)",
		"sharing.edit.hostRequired": "링크를 만들려면 설정 → 공유에서 공유 호스트를 구성하십시오.",
		"sharing.edit.inlineArtifacts": "인라인 아티팩트 포함",
		"sharing.edit.inlineArtifactsHint": "인라인 아티팩트 페이지와 해당 자산, 저장된 data/ 파일을 포함합니다. 방문자는 저장된 데이터를 수정할 수 없습니다.",
		"sharing.edit.keepPassword": "비밀번호 유지",
		"sharing.edit.labelPlaceholder": "예: Alice용",
		"sharing.edit.learn": "공유 알아보기",
		"sharing.edit.live": "실시간 (세션을 따름)",
		"sharing.edit.manageNetwork": "네트워크 접근 관리…",
		"sharing.edit.maxDetail": "최대 상세",
		"sharing.edit.mode": "스냅샷 / 실시간",
		"sharing.edit.networkHint": "네트워크 접근(허용 및 거부 호스트)은 북마크 설정에서 관리합니다.",
		"sharing.edit.noHost": "구성된 공유 호스트가 없습니다. 링크를 만들기 전에 설정 → 공유에서 지정하십시오.",
		"sharing.edit.noNetwork": "이 아티팩트에서는 네트워크 접근이 허용되지 않습니다. 이 아티팩트의 모든 요청은 방문자에게 거부됩니다. 네트워크가 필요하면 북마크 설정에서 허용 호스트를 관리하십시오.",
		"sharing.edit.noPasswordPlaceholder": "비밀번호 없음",
		"sharing.edit.normal": "보통",
		"sharing.edit.notify": "조회 시 알림 받기",
		"sharing.edit.password": "비밀번호 (선택 사항)",
		"sharing.edit.passwordRemovedPlaceholder": "저장 시 제거됨",
		"sharing.edit.passwordUnchangedPlaceholder": "변경 없음 — 입력하면 교체됩니다",
		"sharing.edit.privateLabel": "레이블 (비공개)",
		"sharing.edit.promoteHosts": "다음 호스트는 현재 세션에서만 허용됩니다. 이 아티팩트에서 허용하지 않으면 방문자는 접근할 수 없습니다. 링크를 만들 때 선택한 호스트는 영구적으로 저장됩니다:",
		"sharing.edit.removePassword": "비밀번호 제거",
		"sharing.edit.saveFailed": "공유를 저장하지 못했습니다",
		"sharing.edit.showTitle": "제목 표시",
		"sharing.edit.showTitleHint": "끄면 방문자에게 일반 레이블이 표시됩니다.",
		"sharing.edit.simplified": "간소화",
		"sharing.edit.snapshot": "스냅샷 (현재 시점 고정)",
		"sharing.edit.snapshotData": "스냅샷에는 아티팩트가 data/ 폴더에 저장한 모든 파일이 포함됩니다.",
		"sharing.edit.subagents": "서브에이전트 포함",
		"sharing.edit.timestamps": "타임스탬프 표시",
		"sharing.edit.transcriptWarning": "링크를 가진 사람은 누구나 이 트랜스크립트를 그대로 읽을 수 있습니다. 파일 경로, 명령, 출력이 모두 포함되며 아무것도 가려지지 않습니다.",
		"sharing.edit.unlistedHosts": "위에 나열되지 않은 호스트로 보내는 요청은 방문자에게 거부됩니다.",
		"sharing.edit.updated": "공유를 업데이트했습니다.",
		"sharing.edit.urlCopied": "공유 URL을 복사했습니다.",
		"sharing.edit.viewerTitle": "제목 (방문자에게 표시)",
		"sharing.footer.withBrand": "{brand}로 공유함",
		"sharing.links.actionsLabel": "링크 작업",
		"sharing.links.artifactKind": "아티팩트",
		"sharing.links.cancelDelete": "삭제 취소",
		"sharing.links.cancelRevokeAll": "전체 해지 취소",
		"sharing.links.confirmDelete": "삭제 확인",
		"sharing.links.confirmRevokeAll": "전체 해지 확인",
		"sharing.links.copyUrl": "공유 URL 복사",
		"sharing.links.create": "새 공유 만들기",
		"sharing.links.deleteHint": "이 링크를 영구 삭제",
		"sharing.links.deleteQuestion": "삭제할까요? 되돌릴 수 없습니다.",
		"sharing.links.edit": "공유 설정 편집",
		"sharing.links.empty": "아직 공유 링크가 없습니다.",
		"sharing.links.hostRequired": "먼저 설정 → 공유에서 공유 호스트를 구성해야 합니다.",
		"sharing.links.loading": "불러오는 중…",
		"sharing.links.noLabel": "레이블 없음",
		"sharing.links.noViews": "아직 조회가 없습니다.",
		"sharing.links.outdated": "구버전",
		"sharing.links.outdatedCount": "링크 {count}개가 현재 파일보다 오래되었습니다.",
		"sharing.links.pushAll": "모두에 업데이트 보내기",
		"sharing.links.pushUpdate": "업데이트 보내기",
		"sharing.links.pushUpdateHint": "현재 파일을 이 링크로 보냅니다",
		"sharing.links.revoke": "해지",
		"sharing.links.revokeAll": "전체 해지 ({count})",
		"sharing.links.revokeAllQuestion": "활성 링크 {count}개를 해지할까요? 해지 해제 전까지 작동하지 않습니다.",
		"sharing.links.revokedAll": "활성 링크를 해지했습니다.",
		"sharing.links.revokeHint": "이 링크를 비활성화합니다 (방문자는 404를 받습니다)",
		"sharing.links.sessionKind": "세션",
		"sharing.links.status.active": "활성",
		"sharing.links.status.expired": "만료됨",
		"sharing.links.status.revoked": "해지됨",
		"sharing.links.targetTitle": "공유 링크 — {title}",
		"sharing.links.title": "공유 링크",
		"sharing.links.unnamedArtifact": "이름 없는 아티팩트",
		"sharing.links.unrevoke": "해지 해제",
		"sharing.links.unrevokeHint": "이 링크를 다시 활성화",
		"sharing.links.untitledSession": "제목 없는 세션",
		"sharing.links.updatedAll": "오래된 모든 링크에 업데이트를 보냈습니다.",
		"sharing.links.views": "조회 {count}회",
		"sharing.recent.artifactOpened": "아티팩트 · {date}에 열람",
		"sharing.recent.empty": "이 브라우저에서 연 공유 링크가 아직 없습니다.",
		"sharing.recent.localHistory": "이 브라우저에서 연 링크만 여기에 표시됩니다. 목록은 이 기기에 저장되며 어디로도 전송되지 않습니다.",
		"sharing.recent.remove": "이 목록에서 제거",
		"sharing.recent.sessionOpened": "세션 · {date}에 열람",
		"sharing.recent.title": "공유받은 항목",
		"sharing.session.agentLabel": "에이전트 \"{agent}\"",
		"sharing.session.detailLevel": "상세 수준",
		"sharing.session.fallbackTitle": "공유된 세션",
		"sharing.session.fontSize": "글꼴 크기 ({size}px)",
		"sharing.session.preparing": "이 공유 세션을 준비하고 있습니다. 나중에 이 페이지를 새로 고치십시오.",
		"sharing.session.showTimestamps": "타임스탬프 표시",
		"sharing.session.unavailable": "이 공유는 더 이상 사용할 수 없습니다.",
		"sharing.session.viewOptions": "보기 옵션",
		"sharing.theme.dark": "테마: 어둡게",
		"sharing.theme.light": "테마: 밝게",
		"sharing.theme.system": "테마: 시스템",
		"sidebar.rail.allTimeline": "모든 프로젝트 타임라인",
		"sidebar.rail.artifacts": "아티팩트",
		"sidebar.rail.cancelSpeech": "음성 읽기 요청 취소",
		"sidebar.rail.close": "사이드바 닫기 (Alt+Shift+B)",
		"sidebar.rail.home": "홈",
		"sidebar.rail.inbox": "피어 받은편지함",
		"sidebar.rail.listeningTimeline": "타임라인 읽는 중: {label}",
		"sidebar.rail.newSession": "새 세션",
		"sidebar.rail.open": "사이드바 열기 (Alt+Shift+B)",
		"sidebar.rail.paletteMac": "명령 팔레트 열기 (⌘K)",
		"sidebar.rail.paletteOther": "명령 팔레트 열기 (Ctrl+K)",
		"sidebar.rail.projects": "프로젝트 목록으로 돌아가기",
		"sidebar.rail.searchMac": "전체 텍스트 검색 (⌘⇧F)",
		"sidebar.rail.searchOther": "전체 텍스트 검색 (Ctrl+Shift+F)",
		"sidebar.rail.sessions": "세션",
		"sidebar.rail.settings": "설정",
		"sidebar.rail.stopSpeech": "소리 내어 읽기 정지",
		"startup.accessBlocked.commandTooltip": "클릭하여 복사",
		"startup.accessBlocked.copied": "복사했습니다!",
		"startup.accessBlocked.copyHint": "명령을 클릭하여 복사",
		"startup.accessBlocked.description": "보안을 위해 TwiCC는 비밀번호로 보호되지 않는 동안에는 원격 접근을 거부합니다. TwiCC를 실행 중인 기기에서 비밀번호를 설정하고 다시 시작한 뒤 이 페이지를 다시 로드하십시오:",
		"startup.accessBlocked.manualCopy": "Ctrl/Cmd+C를 눌러 복사",
		"startup.accessBlocked.title": "접근이 차단되었습니다",
		"startup.assetsUnavailable.description": "TwiCC가 파일을 불러오지 못했습니다. 연결을 확인한 뒤 다시 시도하십시오.",
		"startup.backendUnavailable.description": "TwiCC가 백엔드 서버에 연결하지 못했습니다. 백엔드를 다시 시작하고 이 페이지를 새로 고쳐 보십시오.",
		"startup.backendUnavailable.title": "백엔드에 연결할 수 없습니다",
		"summary.actions.regenerate": "다시 생성",
		"summary.status.generating": "생성 중…",
		"summary.status.loading": "불러오는 중…",
		"tasks.description.completed": "작업 {count}개를 모두 완료했습니다",
		"tasks.description.count": "작업 {count}개",
		"tasks.description.invalid": "잘못된 할 일 목록",
		"tasks.description.next": "다음: {task}",
		"tasks.description.progress": "{done}/{total}",
		"telemetry.notice.collection": "TwiCC는 익명 사용 통계를 수집합니다 — 내용은 전혀 없고 횟수만 집계합니다.",
		"telemetry.notice.disableHint": "설정 → 기타 → 익명 텔레메트리에서 언제든지 끌 수 있습니다.",
		"telemetry.notice.gotIt": "확인",
		"telemetry.notice.openSettings": "설정 열기",
		"telemetry.notice.openSource": "오픈 소스",
		"telemetry.notice.purpose": "이를 통해 TwiCC 작성자가 프로젝트가 어떻게 사용되는지 파악할 수 있습니다 — 켜 두셔서 감사합니다. 텔레메트리 코드는 {source}이므로 알려진 것 이상의 동작은 하지 않는지 직접 확인할 수 있습니다.",
		"telemetry.notice.title": "익명 사용 통계",
		"telemetry.notice.transparency": "전송되는 내용은 {page}에서 그대로 확인할 수 있습니다.",
		"telemetry.notice.transparencyPage": "투명성 페이지",
		"terminal.attach.empty": "첨부할 터미널이 없습니다",
		"terminal.attach.header": "터미널 첨부 위치",
		"terminal.attach.label": "상위 레벨에서 터미널 첨부",
		"terminal.attach.title": "터미널 첨부…",
		"terminal.combos.addCombo": "조합 추가",
		"terminal.combos.addGroup": "그룹 추가",
		"terminal.combos.addStep": "+ 단계 추가",
		"terminal.combos.duplicateWarning": "같은 단계로 구성된 조합이 이미 있습니다. 그래도 저장하려면 다시 제출하십시오.",
		"terminal.combos.empty": "아직 사용자 조합이 없습니다. 하나를 추가해 시작하십시오.",
		"terminal.combos.errors.keyRequired": "{number}단계에는 키를 선택해야 합니다.",
		"terminal.combos.errors.stepRequired": "단계가 최소 하나 필요합니다.",
		"terminal.combos.group": "그룹",
		"terminal.combos.groupName": "그룹 이름",
		"terminal.combos.groupPlaceholder": "예: tmux",
		"terminal.combos.keyPlaceholder": "아래에서 선택하거나 클릭한 뒤 키를 누르십시오...",
		"terminal.combos.label": "레이블",
		"terminal.combos.labelHint": "선택 사항 — 버튼의 표기를 대체합니다",
		"terminal.combos.labelPlaceholder": "예: \"tmux:new\"",
		"terminal.combos.noGroup": "없음",
		"terminal.combos.removeStep": "단계 제거",
		"terminal.combos.stepNumber": "{number}단계",
		"terminal.combos.steps": "단계",
		"terminal.combos.title.add": "조합 추가",
		"terminal.combos.title.edit": "조합 편집",
		"terminal.combos.title.manage": "조합 관리",
		"terminal.connection.disconnected": "터미널 연결이 끊어졌습니다",
		"terminal.connection.notStarted": "터미널이 시작되지 않았습니다",
		"terminal.connection.reconnect": "다시 연결",
		"terminal.connection.start": "터미널 시작",
		"terminal.controls.autoAttach": "하위에서 이 터미널 자동 첨부",
		"terminal.controls.autoAttached": "하위에 자동 첨부됨 — 클릭하면 중지합니다",
		"terminal.controls.comment": "선택 영역에 댓글",
		"terminal.controls.copy": "선택 영역 복사",
		"terminal.controls.detach": "터미널 분리",
		"terminal.controls.disableAutoAttach": "하위 자동 첨부 끄기",
		"terminal.controls.disconnect": "연결 끊기",
		"terminal.controls.enableAutoAttach": "하위에 자동 첨부",
		"terminal.controls.kill": "터미널 강제 종료",
		"terminal.controls.paste": "클립보드에서 붙여넣기",
		"terminal.controls.rename": "탭 이름 변경",
		"terminal.controls.scroll": "스크롤",
		"terminal.controls.scrollBottom": "맨 아래로 스크롤",
		"terminal.controls.scrollTop": "맨 위로 스크롤",
		"terminal.controls.select": "선택",
		"terminal.editor.addGroup": "그룹 추가",
		"terminal.editor.errors.groupMissing": "선택한 그룹이 더 이상 없습니다. 다른 그룹을 선택하십시오.",
		"terminal.editor.errors.groupRequired": "그룹 이름은 필수입니다.",
		"terminal.editor.errors.itemChanged": "이 항목 또는 그룹이 변경되었습니다. 항목을 다시 열고 다시 시도하십시오.",
		"terminal.extraKeys.paste": "붙여넣기",
		"terminal.extraKeys.tabs.custom": "사용자 정의",
		"terminal.extraKeys.tabs.essentials": "필수",
		"terminal.extraKeys.tabs.functionKeys": "F 키",
		"terminal.extraKeys.tabs.more": "더 보기",
		"terminal.extraKeys.tabs.snippets": "스니펫",
		"terminal.rename.hint": "최대 {count}자입니다. 비워 두면 기본값으로 초기화됩니다.",
		"terminal.rename.label": "레이블",
		"terminal.rename.title": "터미널 탭 이름 변경",
		"terminal.route.attachedGone": "첨부된 터미널은 더 이상 사용할 수 없습니다.",
		"terminal.route.gone": "`{index}` 터미널은 더 이상 사용할 수 없습니다.",
		"terminal.route.invalid": "요청한 터미널을 사용할 수 없습니다.",
		"terminal.scopes.global": "전역",
		"terminal.scopes.namedWorkspace": "워크스페이스 ({name})",
		"terminal.scopes.project": "프로젝트",
		"terminal.scopes.workspace": "워크스페이스",
		"terminal.scopes.worktree": "워크트리",
		"terminal.snippets.addGroup": "그룹 추가",
		"terminal.snippets.addSnippet": "스니펫 추가",
		"terminal.snippets.appendEnter": "마지막에 Enter 추가",
		"terminal.snippets.duplicateWarning": "이 범위에 같은 레이블의 스니펫이 이미 있습니다. 그래도 저장하려면 다시 제출하십시오.",
		"terminal.snippets.editBeforeSend": "보내기 전에 편집",
		"terminal.snippets.empty": "스니펫 없음",
		"terminal.snippets.emptyHint": "아직 스니펫이 없습니다. 하나를 추가해 시작하십시오.",
		"terminal.snippets.errors.labelRequired": "레이블은 필수입니다.",
		"terminal.snippets.errors.textRequired": "스니펫 텍스트는 필수입니다.",
		"terminal.snippets.group": "그룹",
		"terminal.snippets.groupName": "그룹 이름",
		"terminal.snippets.groupPlaceholder": "예: Git",
		"terminal.snippets.label": "레이블",
		"terminal.snippets.labelPlaceholder": "예: \"git status\"",
		"terminal.snippets.manage": "⚙ 관리",
		"terminal.snippets.newTab": "새 탭",
		"terminal.snippets.noCombos": "사용자 조합 없음",
		"terminal.snippets.noGroup": "없음",
		"terminal.snippets.openInNewTab": "새 탭에서 열기",
		"terminal.snippets.placeholders.hint": "보낼 때 치환되는 플레이스홀더를 삽입하십시오:",
		"terminal.snippets.placeholders.insert": "{placeholder} 삽입",
		"terminal.snippets.scope": "범위",
		"terminal.snippets.send": "보내기",
		"terminal.snippets.sendOptions": "보내기 옵션",
		"terminal.snippets.sendTitle": "스니펫 편집 및 보내기",
		"terminal.snippets.sendToTab": "탭으로 보내기",
		"terminal.snippets.text.label": "스니펫",
		"terminal.snippets.text.placeholder": "예: \"git status --short\"",
		"terminal.snippets.title.add": "스니펫 추가",
		"terminal.snippets.title.edit": "스니펫 편집",
		"terminal.snippets.title.manage": "스니펫 관리",
		"terminal.snippets.unavailable": "보낼 수 없음: 사용할 수 없는 플레이스홀더 — {placeholders}",
		"terminal.snippets.unavailableList": "사용할 수 없음: {placeholders}",
		"terminal.snippets.workspaceProjects": "{workspace} 프로젝트",
		"terminal.snippets.workspaceScope": "워크스페이스 {workspace}",
		"terminal.tabs.currentLabel": "{label} (현재)",
		"terminal.tabs.main": "기본",
		"terminal.tabs.numbered": "터미널 {number}",
		"terminal.tabs.scoped": "{scope}: {terminal}",
		"timeline.backToAllProjects": "모든 프로젝트로 돌아가기",
		"timeline.empty": "아직 이벤트가 없습니다",
		"timeline.event.everySession": "모든 세션 표시",
		"timeline.event.onlySession": "이 세션만",
		"timeline.event.showLess": "간단히 보기",
		"timeline.event.showMore": "더 보기",
		"timeline.filters.authorsGroup": "작업한 사람",
		"timeline.filters.clearAll": "모두 지우기",
		"timeline.filters.eventsGroup": "이벤트",
		"timeline.filters.label": "필터",
		"timeline.filters.noMatches": "이 필터에 맞는 항목이 없습니다",
		"timeline.filters.noViewMatches": "이 필터에서 {view}에 맞는 항목이 없습니다",
		"timeline.filters.providerGroup": "공급자",
		"timeline.filters.remove": "{label} 필터 제거",
		"timeline.filters.reset": "초기화",
		"timeline.filters.showMuted": "음소거된 세션 표시",
		"timeline.filters.view": "보기",
		"timeline.loadFailed": "타임라인을 불러오지 못했습니다",
		"timeline.loading": "불러오는 중…",
		"timeline.loadMoreFailed": "이벤트를 더 불러오지 못했습니다",
		"timeline.message.close": "메시지 닫기",
		"timeline.message.regionLabel": "메시지",
		"timeline.projectNotFound": "프로젝트를 찾을 수 없습니다",
		"timeline.session.pinned": "고정됨",
		"timeline.session.unread": "읽을 새 내용",
		"timeline.speech.finalOnly": "턴 종료 메시지만 읽기",
		"timeline.speech.paused": "타임라인 읽기가 일시 중지되었습니다. 타임라인 듣기 정지",
		"timeline.speech.readNew": "새 어시스턴트 메시지 소리 내어 읽기",
		"timeline.speech.stopReading": "새 어시스턴트 메시지 소리 내어 읽기 정지",
		"timeline.speech.resumeReading": "자동 읽기 다시 시작",
		"timeline.title": "타임라인",
		"tips.entries.activeSessionsAcrossProjects.title": "모든 프로젝트의 활성 세션 보기",
		"tips.entries.agentSettingsPresets.title": "모델 프리셋 재사용",
		"tips.entries.applySettings.title": "메시지 없이 에이전트 설정 변경",
		"tips.entries.archiveSessions.title": "오래된 세션 보관",
		"tips.entries.artifacts.title": "아티팩트",
		"tips.entries.attachFiles.title": "파일을 끌어다 놓아 첨부",
		"tips.entries.chooseProvider.title": "세션의 공급자 선택",
		"tips.entries.codeComments.title": "코드 줄에 댓글",
		"tips.entries.commandPaletteMac.title": "명령 팔레트: Cmd+K",
		"tips.entries.commandPaletteNonMac.title": "명령 팔레트: Ctrl+K",
		"tips.entries.defaultWorktreeDirectory.title": "워크트리 기본 위치 선택",
		"tips.entries.detachSession.title": "세션을 따로 표시",
		"tips.entries.displayModes.title": "상세 수준 조절",
		"tips.entries.dockableLayouts.title": "레이아웃 재배치 및 저장",
		"tips.entries.downloadFolder.title": "폴더 전체 다운로드",
		"tips.entries.draftSessions.title": "초안으로 작업 미리 준비",
		"tips.entries.elementComments.title": "페이지 요소에 댓글",
		"tips.entries.emergencyStop.title": "긴급 정지: Esc 세 번",
		"tips.entries.filesOptions.title": "파일 옵션 메뉴",
		"tips.entries.filesPreview.title": "파일 편집 및 미리보기",
		"tips.entries.fullTextSearchMac.title": "모든 세션 검색: Cmd+Shift+F",
		"tips.entries.fullTextSearchNonMac.title": "모든 세션 검색: Ctrl+Shift+F",
		"tips.entries.gitOptions.title": "Git 옵션 메뉴",
		"tips.entries.inSessionSearchMac.title": "세션 내 검색: Cmd+F",
		"tips.entries.inSessionSearchNonMac.title": "세션 내 검색: Ctrl+F",
		"tips.entries.keyboardShortcutsList.title": "모든 단축키 찾기",
		"tips.entries.markUnread.title": "세션을 읽음/읽지 않음으로 표시",
		"tips.entries.messageInserts.title": "메시지 입력창 빠른 삽입",
		"tips.entries.messageSnippets.title": "메시지 스니펫 재사용",
		"tips.entries.messageSummaries.title": "짧게 요약해서 읽기",
		"tips.entries.mobileSessionHeader.title": "세션 이름을 눌러 작업 실행",
		"tips.entries.newSessionAnywhere.title": "어느 프로젝트에서나 세션 시작",
		"tips.entries.notifications.title": "에이전트 완료 시 알림 받기",
		"tips.entries.orchestration.title": "여러 에이전트 오케스트레이션",
		"tips.entries.projectAgentDefaults.title": "프로젝트별 에이전트 기본값 설정",
		"tips.entries.projectPage.title": "프로젝트 전용 페이지 열기",
		"tips.entries.projectSelectorMenu.title": "선택기에서 프로젝트 관리",
		"tips.entries.projectTrust.title": "프로젝트 신뢰",
		"tips.entries.quotaWakeup.title": "5시간 할당량 창 추가로 받기",
		"tips.entries.renameSessions.title": "세션 이름을 원하는 대로",
		"tips.entries.selectionComments.title": "선택한 텍스트에 댓글",
		"tips.entries.sendSnippetLongPress.title": "길게 눌러 스니펫 보내기",
		"tips.entries.sessionCompactView.title": "화면에 세션 더 많이 표시",
		"tips.entries.sessionLinks.title": "에이전트를 다른 세션으로 안내",
		"tips.entries.sessionMultiSelect.title": "여러 세션을 한 번에 조작",
		"tips.entries.sessionPins.title": "중요한 세션 고정 유지",
		"tips.entries.sessionSwitcher.title": "최근 세션 간 전환",
		"tips.entries.sharing.title": "세션 또는 아티팩트 공유",
		"tips.entries.startSessionFromSelection.title": "후속 작업 이어서 시작",
		"tips.entries.steerRunningAgent.title": "실행 중인 에이전트 방향 전환",
		"tips.entries.terminalCopyOnSelect.title": "터미널 선택 영역 자동 복사",
		"tips.entries.terminalOptionAsMeta.title": "터미널에서 ⌥를 Meta로 사용",
		"tips.entries.terminalSnippets.title": "터미널 명령 재사용",
		"tips.entries.terminalTabs.title": "터미널: 탭과 지속 세션",
		"tips.entries.textToSpeech.title": "메시지 소리 내어 듣기",
		"tips.entries.timeline.title": "여러 세션 함께 지켜보기",
		"tips.entries.timelineSpeech.title": "새 응답 음성 알림",
		"tips.entries.tipsList.title": "모든 팁 보기",
		"tips.entries.titleSuggestions.title": "세션 제목 사용자 지정",
		"tips.entries.twiccSkills.title": "TwiCC 기록에 대해 질문",
		"tips.entries.uploadFiles.title": "다른 기기에서 파일 업로드",
		"tips.entries.usageQuotas.title": "사용량 지켜보기",
		"tips.entries.workspaces.title": "프로젝트를 워크스페이스로 묶기",
		"tips.entries.worktrees.title": "새 워크트리에서 세션 시작",
		"tips.toast.label": "팁",
		"tips.toast.loadFailed": "팁 내용을 불러오지 못했습니다.",
		"tips.toast.loading": "불러오는 중…",
		"tips.toast.next": "다음 팁",
		"tts.controls.cancelRequest": "요청 취소",
		"tts.controls.readAloud": "소리 내어 읽기",
		"tts.controls.stopReading": "읽기 중지",
		"usage.auth.copyCommand": "클릭하여 복사",
		"usage.auth.disable": "공급자 비활성화",
		"usage.auth.launchTerminal": "터미널에서 실행",
		"usage.auth.less": "간단히",
		"usage.auth.more": "자세히",
		"usage.auth.notAuthenticated": "{provider} 인증되지 않음",
		"usage.auth.recheck": "다시 확인",
		"usage.auth.runCommand": "{command} 명령을 실행합니다.",
		"usage.extra.credits": "{count} 크레딧",
		"usage.extra.label": "추가",
		"usage.extra.monthlyLimit": "월 한도",
		"usage.extra.remaining": "잔여",
		"usage.extra.reset": "초기화",
		"usage.extra.usage": "사용량",
		"usage.extra.used": "사용",
		"usage.lastUpdate": "마지막 업데이트",
		"usage.period.fiveHours": "5시간",
		"usage.period.fiveHoursShort": "5시간",
		"usage.period.sevenDays": "7일",
		"usage.period.sevenDaysShort": "7일",
		"usage.provider.label": "{provider} 사용량",
		"usage.provider.next": "클릭하여 다음 공급자로 전환",
		"usage.quota.back": "{moment} 전",
		"usage.quota.burnRate": "소모 속도",
		"usage.quota.capped": "상한 적용: 소모 속도가 100%를 넘습니다. 30일 예상치는 상한값을 사용합니다.",
		"usage.quota.currentPace": "현재 속도 기준",
		"usage.quota.exhausted": "할당량 소진",
		"usage.quota.gap": "이후 초기화까지 {duration} 동안 할당량이 없습니다",
		"usage.quota.last": "지난 {duration}",
		"usage.quota.left": "{duration} 동안 최대 {percent}의 할당량을 사용할 수 있습니다",
		"usage.quota.moment.compact": "{day} {time}",
		"usage.quota.moment.day": "{day}에",
		"usage.quota.moment.time": "{time}에",
		"usage.quota.moment.timeDay": "{day} {time}에",
		"usage.quota.monthlyEstimate": "30일 예상",
		"usage.quota.nextProvider": "클릭하여 다음 공급자로 전환",
		"usage.quota.notStarted": "기간이 아직 시작되지 않았습니다",
		"usage.quota.noUsage": "이 기간에 기록된 사용량이 없습니다.",
		"usage.quota.onLimit": "한도에 도달",
		"usage.quota.onTrack": "정상 속도",
		"usage.quota.periodEstimate": "{period} 예상",
		"usage.quota.resets": "{time}에 초기화",
		"usage.quota.runsOut": "{moment}에 할당량이 소진됩니다",
		"usage.quota.span.days": "{days}일",
		"usage.quota.span.daysHours": "{days}일 {hours}시간",
		"usage.quota.span.hours": "{hours}시간",
		"usage.quota.span.hoursMinutes": "{hours}시간 {minutes}분",
		"usage.quota.span.minutes": "{minutes}분",
		"usage.quota.spent": "소비",
		"usage.quota.switchPeriod": "클릭하여 5시간과 7일 사이를 전환",
		"usage.quota.time": "시간",
		"usage.quota.usage": "사용량",
		"usage.quota.viewGraph": "그래프 보기",
		"usage.refreshNow": "지금 새로 고침",
		"usage.staleWarning": "데이터가 오래되었을 수 있습니다",
		"workflows.detail.agentCount": "{number}개 에이전트",
		"workflows.detail.arguments": "인수",
		"workflows.detail.completedPhases": "전체 {total}개 단계 중 {completed}개 완료",
		"workflows.detail.description": "설명",
		"workflows.detail.detectionUnavailable": "이 워크플로의 에이전트 {status} — 해당 에이전트는 미배정 항목 아래에 묶입니다.",
		"workflows.detail.incomplete": "이 워크플로는 완료로 표시되었지만 {phases}만 완료되었습니다 — 일찍 중단되었을 수 있습니다.",
		"workflows.detail.interrupted": "이 워크플로는 완료되기 전에 {status} 상태가 되었습니다 — 끝까지 실행되지 않았습니다. 필요하면 에이전트에게 재개를 요청할 수 있습니다.",
		"workflows.detail.interruptedStatus": "중단됨",
		"workflows.detail.phaseNumber": "단계 {number}",
		"workflows.detail.phases": "단계",
		"workflows.detail.phasesNotDetected": "단계를 감지하지 못했습니다",
		"workflows.detail.prompt": "프롬프트",
		"workflows.detail.result": "결과",
		"workflows.detail.unassigned": "미배정",
		"workflows.detail.unassignedHint": "어떤 단계에도 배정되지 않은 에이전트",
		"workflows.detail.viewAgent": "에이전트 보기",
		"workflows.empty": "이 세션에 워크플로가 없습니다.",
		"workflows.loadFailed": "워크플로를 불러오지 못했습니다",
		"workflows.loading": "불러오는 중…",
		"workflows.states.completed": "완료됨",
		"workflows.states.interrupted": "중단됨",
		"workflows.states.pending": "대기 중",
		"workflows.states.running": "실행 중",
		"workspace.actions.archive": "워크스페이스 보관",
		"workspace.actions.create": "새 워크스페이스",
		"workspace.actions.manage": "워크스페이스 관리",
		"workspace.actions.manageOne": "워크스페이스 관리",
		"workspace.actions.unarchive": "워크스페이스 보관 해제",
		"workspace.card.actionsTooltip": "워크스페이스 작업",
		"workspace.card.activityTooltip": "워크스페이스 활동(주당 메시지 턴)",
		"workspace.card.costTooltip": "워크스페이스 총비용",
		"workspace.card.lastActivityAt": "마지막 활동: {date}",
		"workspace.card.menuLabel": "워크스페이스 메뉴",
		"workspace.card.noVisibleProjects": "표시되는 프로젝트가 없습니다",
		"workspace.card.sessionCountTooltip": "워크스페이스 프로젝트 전체 세션 수",
		"workspace.delete.cancelTooltip": "삭제 취소",
		"workspace.delete.confirmLabel": "삭제?",
		"workspace.delete.confirmTooltip": "삭제 확인",
		"workspace.dialog.createTitle": "새 워크스페이스",
		"workspace.dialog.editTitle": "워크스페이스 편집",
		"workspace.edit.browserUrls.hint": "이 워크스페이스 프로젝트의 세션 브라우저 탭에 저장되는 URL입니다. 선택한 URL이 홈 기본값이 됩니다. 프로젝트에 자체 저장된 URL이 있으면 그것이 우선합니다.",
		"workspace.edit.name.errors.duplicate": "같은 이름의 워크스페이스가 이미 있습니다.",
		"workspace.edit.name.errors.required": "이름은 필수입니다.",
		"workspace.edit.name.errors.tooLong": "이름은 20자 이하여야 합니다.",
		"workspace.edit.name.placeholder": "예: \"프론트엔드 작업\"",
		"workspace.edit.patterns.addExistingHint": "기존에 일치하는 프로젝트를 추가하려면 {action}을 클릭하십시오.",
		"workspace.edit.patterns.addMatching": "일치하는 프로젝트 지금 추가",
		"workspace.edit.patterns.hint": "디렉터리가 패턴과 일치하는 새 프로젝트는 감지되면 자동으로 추가됩니다.",
		"workspace.edit.patterns.label": "프로젝트 자동 추가 패턴",
		"workspace.edit.patterns.noneDefined": "정의된 패턴이 없습니다",
		"workspace.edit.patterns.noNewProjects": "새 프로젝트를 찾지 못했습니다",
		"workspace.edit.patterns.placeholder": "예: /home/user/projects/*",
		"workspace.edit.patterns.projectsAdded": "{count}개 프로젝트 추가됨",
		"workspace.edit.patterns.remove": "패턴 제거",
		"workspace.edit.patterns.wildcardHint": "와일드카드로는 {wildcard}를 사용합니다. 디렉터리만 지정하면 그 안의 모든 프로젝트와 일치합니다.",
		"workspace.edit.projects.addPlaceholder": "프로젝트 추가...",
		"workspace.edit.projects.allArchived": "이 워크스페이스의 모든 프로젝트가 보관됨(숨김) 상태입니다.",
		"workspace.edit.projects.empty": "아직 추가된 프로젝트가 없습니다.",
		"workspace.edit.projects.remove": "프로젝트 제거",
		"workspace.list.empty": "아직 워크스페이스가 없습니다. 하나를 만들어 시작할 수 있습니다.",
		"workspace.list.intro": "워크스페이스를 사용하면 프로젝트를 함께 묶어 작업의 일부에만 집중할 수 있습니다. 위쪽의 {createIcon} 버튼으로 만들 수 있습니다.",
		"workspace.list.showArchived": "보관된 워크스페이스 표시",
		"workspace.peers.answeredBy.peer": "{peer}의 응답",
		"workspace.peers.answeredBy.peerAgent": "{peer}의 에이전트 응답",
		"workspace.peers.answeredBy.you": "내 응답",
		"workspace.peers.answeredBy.yourAgent": "내 에이전트의 응답",
		"workspace.peers.attachments.errors.draft": "TwiCC가 모든 첨부 파일을 초안에 추가하지 못했습니다. 피어 메시지는 다른 세션으로 전달할 수 있습니다.",
		"workspace.peers.inbox.empty": "아직 피어 메시지가 없습니다.",
		"workspace.peers.inbox.noMatches": "필터와 일치하는 메시지가 없습니다.",
		"workspace.peers.routing.project": "{project}에서",
		"workspace.peers.routing.session": "세션 “{session}”",
		"workspace.peers.routing.sessionProject": "{project}의 세션 “{session}”",
		"workspace.projectCount": "{count}개 프로젝트",
		"workspace.status.archived": "보관된 워크스페이스",
		"backend.agent.deliveryUnresolved": "메시지 전달이 아직 확인되지 않았으므로 다시 시도하지 마십시오",
		"backend.agent.creationIdOwned": "이미 다른 세션이 이 생성 ID를 사용 중입니다.",
		"backend.agent.startFailed.working_directory_missing": "{provider}가 시작되지 않았습니다: 작업 디렉터리 {directory} 경로가 존재하지 않습니다.",
		"backend.agent.startFailed.cli_not_found": "{provider}가 시작되지 않았습니다: 프로그램을 찾지 못했습니다.",
		"backend.agent.startFailed.permission_denied": "{provider}가 시작되지 않았습니다: 시스템이 접근을 거부했습니다.",
		"backend.agent.startFailed.start_failed": "{provider}가 시작되지 않았습니다: {diagnostic}",
		"backend.claude.process_already_started": "프로세스가 이미 시작되었습니다",
		"backend.claude.process_not_started": "프로세스가 시작되지 않았습니다",
		"backend.claude.cannot_send_state": "{state} 상태에서는 메시지를 보낼 수 없습니다",
		"backend.claude.start_failed": "프로세스를 시작하지 못했습니다: {diagnostic}",
		"backend.claude.send_failed": "메시지를 보내지 못했습니다: {diagnostic}",
		"backend.claude.waiting_subagents": "{count}개 서브에이전트 대기 중",
		"backend.claude.monitoring": "모니터링 중",
		"backend.claude.waiting_wakeup": "예약된 깨우기 대기 중({time})",
		"backend.claude.waiting_shells": "백그라운드 셸 {count}개 대기 중",
		"backend.claude.compacting": "압축 중",
		"backend.claude.reported_error": "Claude가 보고한 오류: {diagnostic}",
		"backend.claude.reported_unknown_error": "Claude가 보고한 오류: 알 수 없는 오류",
		"backend.claude.sdk_error": "SDK 오류: {diagnostic}",
		"backend.claude.message_loop_error": "메시지 루프에서 예기치 않은 오류: {diagnostic}",
		"backend.claude.delivery_unresolved": "메시지 전달이 아직 확인되지 않았으므로 다시 시도하지 마십시오",
		"backend.claude.stopped_before_delivery": "보내지 않았습니다: 메시지가 전달되기 전에 세션이 정지했습니다.",
		"backend.claude.superseded_before_delivery": "보내지 않았습니다: 이 메시지가 전달되기 전에 더 새로운 메시지가 세션을 넘겨받았습니다.",
		"backend.claude.restart_ended_before_delivery": "보내지 않았습니다: 이 메시지를 전달하던 세션 재시작이 전달하지 못한 채 끝났습니다.",
		"backend.claude.agent_cannot_send_state": "메시지를 보낼 수 없습니다: 에이전트가 {state} 상태입니다",
		"backend.claude.message_required": "메시지 없이 새 에이전트를 시작할 수 없습니다",
		"backend.claude.session_already_active": "{session_id} 세션이 이미 존재하며 활성 상태입니다",
		"backend.claude.binary_not_found": "{path}에서 번들된 Claude 바이너리를 찾지 못했습니다",
		"backend.claude.unknown_tool_error": "알 수 없는 오류",
		"backend.claude.usage_missing_keys": "필수 키가 없습니다: {keys}",
		"backend.claude.usage_file_valid": "유효한 사용량 파일",
		"backend.claude.title_non_printable": "제목에 인쇄할 수 없는 문자를 포함할 수 없습니다",
		"backend.claude.title_source_changed": "제목 수집 중 Claude 소스가 변경되었습니다",
		"backend.claude.title_drain_incomplete": "Claude 제목 수집이 완료되지 않았습니다",
		"backend.claude.prior_process_drain_incomplete": "이전 Claude 프로세스의 최종 수집이 완료되지 않았습니다",
		"backend.claude.final_title_drain_incomplete": "최종 Claude 제목 수집이 완료되지 않았습니다",
		"backend.claude.native_manifest_mismatch": "네이티브 파트가 인라인 매니페스트 항목과 일치하지 않습니다",
		"backend.codex.actionDenied": "사용자가 이 작업을 거부했습니다",
		"backend.codex.actionAutoDenied": "TwiCC가 이 작업을 자동으로 거부했습니다: 제때 응답한 사람이 없습니다",
		"backend.codex.agentDead": "메시지를 보낼 수 없습니다: 에이전트가 종료되었습니다",
		"backend.codex.agentStateCannotSend": "메시지를 보낼 수 없습니다: 에이전트가 {state} 상태입니다",
		"backend.codex.appServerClosed": "Codex app-server가 예기치 않게 정지했습니다.",
		"backend.codex.asyncQuestionDismissalInvalid": "잘못된 비동기 질문 닫기 요청",
		"backend.codex.asyncQuestionsInvalid": "잘못된 질문 응답",
		"backend.codex.asyncQuestionsStale": "이 질문은 더 이상 사용할 수 없습니다",
		"backend.codex.attachmentNativePartsMismatch": "네이티브 파트가 인라인 매니페스트 항목과 일치하지 않습니다",
		"backend.codex.attachmentNativeUnsupported": "Codex에는 {kind} 첨부 파일에 대한 네이티브 입력이 없습니다",
		"backend.codex.attachmentsWithCommand": "명령과 함께 첨부 파일을 보낼 수 없습니다",
		"backend.codex.commandWhileWorking": "어시스턴트가 작업 중일 때는 /{command} 명령을 실행할 수 없습니다",
		"backend.codex.compacting": "압축 중",
		"backend.codex.compactionFailed": "압축에 실패했습니다: {diagnostic}",
		"backend.codex.deliveryUncertain": "메시지 전달이 아직 확인되지 않았으므로 다시 시도하지 마십시오",
		"backend.codex.deliveryUnresolved": "전달이 아직 확인되지 않았습니다",
		"backend.codex.exitCode": "종료 코드 {code}",
		"backend.codex.goalContinuationEnded": "방향 전환할 수 없습니다: 목표 이어가기가 이미 종료되었습니다",
		"backend.codex.goalContinuationFailed": "목표 이어가기에 실패했습니다: {diagnostic}",
		"backend.codex.goalFailed": "/goal 실행에 실패했습니다: {diagnostic}",
		"backend.codex.goalTurnUnavailable": "방향 전환할 수 없습니다: 제때 활성 목표 턴이 생기지 않았습니다",
		"backend.codex.goalUsage": "사용법: /goal {'<'}objective{'>'}  또는  /goal clear",
		"backend.codex.messageRequired": "메시지 없이 새 에이전트를 시작할 수 없습니다",
		"backend.codex.migrationProgress": "Codex 레거시 세션 마이그레이션 중({done} / {total})",
		"backend.codex.migrationProgressSetAside": "Codex 레거시 세션 마이그레이션 중({done} / {total}, {setAside}개 보류)",
		"backend.codex.modelUnresolved": "이 세션에 대해 확인된 모델이 없습니다",
		"backend.codex.openTurnFailed": "턴을 열지 못했습니다: {diagnostic}",
		"backend.codex.patchDeclined": "패치 거부됨",
		"backend.codex.patchFailed": "패치 실패",
		"backend.codex.permissionsRefused": "사용자가 권한을 거절했습니다",
		"backend.codex.planFailed": "/plan 실행에 실패했습니다: {diagnostic}",
		"backend.codex.questionAnswersWithCommand": "질문 응답은 명령과 함께 보낼 수 없습니다",
		"backend.codex.reconnecting": "다시 연결 중",
		"backend.codex.reconnectingAttempt": "다시 연결 중({max}회 중 {attempt}회 시도)",
		"backend.codex.retryAfterDelay": "대기 중, {time}쯤 다시 시도합니다",
		"backend.codex.retryAfterHttpError": "HTTP {status} 오류 후 대기 중, {time}쯤 다시 시도합니다",
		"backend.codex.retryAfterRequestLimit": "Codex가 요청 한도를 보고했습니다. {time}쯤 다시 시도합니다",
		"backend.codex.runtimeIntegrityFailed": "{name}의 sha256이 일치하지 않습니다: 예상 {expected}, 실제 {actual}",
		"backend.codex.runtimeUnsupportedPlatform": "system={system} machine={machine}에 해당하는 Codex 바이너리가 없습니다. 지원 대상: {supported}.",
		"backend.codex.scriptFailed": "스크립트 실패",
		"backend.codex.sendAfterSteerFailed": "방향 전환이 거부된 뒤 일반 전송에 실패했습니다: {diagnostic}",
		"backend.codex.steerAfterSendFailed": "일반 전송 실패 후 방향 전환에 실패했습니다: {diagnostic}",
		"backend.codex.steerFailed": "방향 전환에 실패했습니다: {diagnostic}",
		"backend.codex.steerHandshakeTimeout": "방향 전환할 수 없습니다: 턴 핸드셰이크가 제때 완료되지 않았습니다",
		"backend.codex.steerRetryUnavailable": "방향 전환을 다시 시도할 수 없습니다: 일반 전송이 실패한 뒤 활성 턴이 없습니다: {diagnostic}",
		"backend.codex.steerTurnEnded": "방향 전환할 수 없습니다: 방향 전환을 보내기 전에 턴이 종료되었습니다",
		"backend.codex.subagentNotFound": "서브에이전트를 찾을 수 없습니다",
		"backend.codex.subagentShutdown": "서브에이전트가 종료되었습니다",
		"backend.codex.toolError": "도구 오류",
		"backend.codex.turnCancelled": "사용자가 이 턴을 취소했습니다",
		"backend.codex.turnInterrupted": "사용자가 턴을 중단했습니다",
		"backend.codex.turnRunFailed": "턴 실행에 실패했습니다: {diagnostic}",
		"backend.codex.usageFileValid": "유효한 Codex 사용량 파일",
		"backend.codex.usageMissingKeys": "필수 키가 없습니다: {keys}",
		"backend.codex.waiting": "대기 중",
		"backend.codex.waitingForSubagents": "{count}개 서브에이전트 대기 중",
		"backend.codex.waitingForShells": "백그라운드 셸 {count}개 대기 중",
		"backend.attachments.invalid_key": "첨부 파일 {field} 값이 올바르지 않습니다",
		"backend.attachments.ref_object": "첨부 파일 ref는 객체여야 합니다",
		"backend.attachments.id_uuid": "첨부 파일 id는 UUID여야 합니다",
		"backend.attachments.id_canonical_uuid": "첨부 파일 id는 정규 UUID여야 합니다",
		"backend.attachments.not_found": "첨부 파일을 찾을 수 없습니다",
		"backend.attachments.invalid_promotion": "잘못된 승격 기록",
		"backend.attachments.promoted_missing": "승격된 파일이 더 이상 존재하지 않습니다",
		"backend.attachments.upload_incomplete": "업로드가 완료되지 않았습니다",
		"backend.attachments.invalid_ready": "잘못된 준비 완료 표시",
		"backend.attachments.ready_mismatch": "파일이 준비 완료 표시와 일치하지 않습니다",
		"backend.attachments.unreadable": "파일을 읽을 수 없습니다",
		"backend.attachments.promoted_outside": "승격된 파일이 첨부 파일 디렉터리 밖에 있습니다",
		"backend.attachments.stage_invalid_name": "{name} 파일을 스테이징할 수 없습니다: 파일 이름이 올바른 텍스트가 아닙니다",
		"backend.attachments.stage_failed": "{name} 파일을 스테이징할 수 없습니다: {detail}",
		"backend.attachments.invalid_session_id": "잘못된 세션 id",
		"backend.attachments.claim_failed": "{name} 파일을 확보하지 못했습니다: {detail}",
		"backend.attachments.place_failed": "{name} 파일을 배치할 수 없습니다: {detail}",
		"backend.attachments.no_free_name": "첨부 파일 디렉터리에 사용 가능한 파일 이름이 없습니다",
		"backend.attachments.no_prepared_source": "항목에 준비된 원본이 없습니다",
		"backend.attachments.with_command": "명령과 함께 첨부 파일을 보낼 수 없습니다",
		"backend.attachments.list_required": "attachments는 목록이어야 합니다",
		"backend.attachments.legacy_conflict": "attachments는 images 또는 documents와 함께 사용할 수 없습니다",
		"backend.attachments.object_required": "각 첨부 파일은 객체여야 합니다",
		"backend.attachments.duplicate": "같은 첨부 파일이 두 번 나열되었습니다",
		"backend.attachments.commit_failed": "첨부 파일을 커밋할 수 없습니다: {detail}",
		"backend.attachments.no_staged_file": "항목에 스테이징된 파일이 없습니다",
		"backend.attachments.staged_size_changed": "스테이징된 파일의 크기가 변경되었습니다",
		"backend.attachments.inline_part_missing": "인라인 항목에 네이티브 파트가 없습니다",
		"backend.sessions.unavailable": "{session_id} 세션을 사용할 수 없습니다({reason}): TwiCC가 기록을 읽거나 세션을 이어갈 수 없습니다.",
		"backend.sessions.id_string": "session_id는 문자열이어야 합니다",
		"backend.sessions.id_required": "session_id는 필수입니다",
		"backend.sessions.project_required": "project_id는 필수입니다",
		"backend.sessions.provider_required": "provider는 필수입니다",
		"backend.sessions.new_text_required": "새 세션에는 text가 필요합니다",
		"backend.sessions.unknown_provider": "알 수 없는 공급자: {provider}",
		"backend.sessions.project_not_found": "{project_id} 프로젝트를 찾을 수 없습니다",
		"backend.sessions.project_no_directory": "{project_id} 프로젝트에 디렉터리가 설정되어 있지 않습니다",
		"backend.sessions.project_read_only": "이 프로젝트는 읽기 전용입니다. 디렉터리가 프로젝트 없는 세션 폴더입니다.",
		"backend.sessions.projectless_worktree": "프로젝트 없는 세션은 워크트리에서 실행할 수 없습니다.",
		"backend.sessions.projectless_folder_not_found": "세션 폴더 {path}를 찾을 수 없습니다",
		"backend.sessions.projectless_folder_conflict": "세션 폴더 {path}가 이미 있습니다",
		"backend.sessions.no_session_folder": "이 세션에는 세션 폴더가 없습니다",
		"backend.sessions.invalid_spawned_by": "spawned_by 세션({session_id})이 존재하지 않습니다",
		"backend.sessions.annotations_object": "annotations는 JSON 객체여야 합니다.",
		"backend.sessions.annotations_serializable": "annotations는 JSON으로 직렬화할 수 있어야 합니다: {detail}",
		"backend.sessions.goal_not_found": "목표를 찾을 수 없습니다(대체되었을 수 있습니다)",
		"backend.sessions.goal_active": "활성 목표는 닫을 수 없습니다",
		"backend.sessions.annotation_operation_object": "#{index}번 작업은 객체여야 합니다.",
		"backend.sessions.annotation_path_invalid": "#{index}번 작업의 주석 경로가 올바르지 않습니다.",
		"backend.sessions.annotation_op_unknown": "#{index}번 작업에 알 수 없는 op가 있습니다: {op}.",
		"backend.sessions.annotation_operation_failed": "주석을 적용하는 중 #{index}번 작업({op})이 실패했습니다: {detail}",
		"backend.sessions.annotation_scalar_conflict": "주석 경로({path})가 기존 스칼라 값과 충돌합니다.",
		"backend.sessions.annotation_object_conflict": "주석 경로({path})가 기존 객체를 대체하게 됩니다.",
		"backend.settings.origin_structural": "경로, 쿼리, 프래그먼트가 없는 호스트 이름이나 HTTP(S) 오리진을 입력하십시오.",
		"backend.settings.share_external_conflict": "공유 호스트는 외부 주소와 다른 호스트 이름을 사용해야 합니다.",
		"backend.settings.share_peer_conflict": "공유 호스트는 피어 주소와 다른 호스트 이름을 사용해야 합니다.",
		"backend.settings.peer_external_conflict": "피어 주소와 외부 주소는 같은 오리진이거나 서로 다른 authority를 사용해야 합니다.",
		"backend.settings.boolean_required": "boolean이어야 합니다.",
		"backend.settings.mcp_password_required": "외부 MCP를 사용하려면 TwiCC 비밀번호가 필요합니다.",
		"backend.settings.mcp_https_origin": "전용 HTTPS 오리진을 입력하십시오.",
		"backend.settings.mcp_origin_required": "전용 MCP 오리진이 필요합니다.",
		"backend.settings.mcp_hostname_conflict": "MCP는 별도의 호스트 이름을 사용해야 합니다.",
		"backend.worktrees.project_not_found": "프로젝트({project_id})를 찾을 수 없습니다.",
		"backend.worktrees.not_git_repo": "프로젝트({project_id})가 Git 저장소가 아닙니다.",
		"backend.worktrees.project_exists": "이 디렉터리에 대한 프로젝트가 이미 있습니다.",
		"backend.worktrees.move_conflict": "이 워크트리는 더 이상 이동 대상으로 사용할 수 없습니다.",
		"backend.worktrees.move_created_conflict": "Git이 디스크에 워크트리를 만들었지만 대상으로 선택할 수 없습니다.",
		"backend.worktrees.absolute_path": "경로는 절대 경로여야 합니다.",
		"backend.worktrees.branch_required": "브랜치는 필수입니다.",
		"backend.worktrees.start_from_missing": "시작 지점 브랜치가 존재하지 않습니다.",
		"backend.worktrees.not_linked": "이 저장소에 연결된 워크트리 경로가 아닙니다.",
		"backend.worktrees.directory_missing": "워크트리 디렉터리가 디스크에 존재하지 않습니다.",
		"backend.peers.host_unset": "설정 → 피어에서 피어 주소를 먼저 구성하십시오.",
		"backend.peers.invalid_url": "피어 주소는 절대 http(s) URL이어야 합니다.",
		"backend.peers.ambiguous": "이 주소를 사용하는 피어가 여러 개 있습니다.",
		"backend.peers.reconnect_required": "이 주소의 기존 피어를 다시 연결하십시오.",
		"backend.peers.duplicate": "이 주소를 사용하는 피어가 이미 있습니다.",
		"backend.peers.request_rejected": "원격 인스턴스가 피어 요청을 거부했습니다.",
		"backend.peers.not_found": "피어가 더 이상 존재하지 않습니다.",
		"backend.peers.not_pending": "이 피어는 승인 대기 상태가 아닙니다.",
		"backend.peers.not_verified": "요청자가 아직 인증 코드를 확인하지 않았습니다.",
		"backend.peers.host_accept": "승인하기 전에 피어 주소를 구성하십시오.",
		"backend.peers.accept_rejected": "원격 인스턴스가 승인을 거부했습니다.",
		"backend.peers.no_request": "이 피어에는 확인할 발신 요청이 없습니다.",
		"backend.peers.bad_code": "잘못된 코드입니다 — 피어와 확인하십시오.",
		"backend.peers.code_regenerated": "시도가 너무 많습니다 — 피어의 코드가 재생성되었으니 새 코드를 요청하십시오.",
		"backend.peers.relationship_gone": "피어에 더 이상 이 대기 중인 요청이 없습니다 — 상대방에게 확인을 요청하거나 피어를 제거한 뒤 다시 추가하십시오.",
		"backend.peers.verify_failed": "확인을 완료할 수 없습니다 — 피어와의 관계를 확인하십시오.",
		"backend.peers.reconnect_changed": "다시 연결이 변경되었습니다.",
		"backend.peers.remove_pending_only": "최초의 대기 중인 요청만 제거할 수 있습니다.",
		"backend.peers.revoke_established_only": "설정된 피어만 해지할 수 있습니다.",
		"backend.peers.host_reconnect": "다시 연결하기 전에 피어 주소를 구성하십시오.",
		"backend.peers.reconnect_state": "끊어졌거나 해지된 피어만 다시 연결할 수 있습니다.",
		"backend.peers.reconnect_received": "이 피어에는 수신된 다시 연결 요청이 있습니다.",
		"backend.peers.reconnect_invalid": "다시 시도하기 전에 이 다시 연결 시도를 취소하십시오.",
		"backend.peers.reconnect_rejected": "원격 인스턴스가 다시 연결 요청을 거부했습니다.",
		"backend.peers.reconnect_not_sent": "이 피어에는 보낸 다시 연결 시도가 없습니다.",
		"backend.peers.cancel_unreachable": "원격 인스턴스에 연결할 수 없습니다. 다시 연결 요청이 취소되지 않았습니다. 다시 시도하십시오.",
		"backend.peers.cancel_failed": "원격 인스턴스가 다시 연결 요청을 취소하지 않았습니다. 다시 시도하십시오.",
		"backend.peer_messages.title_string": "title은 문자열이어야 합니다",
		"backend.peer_messages.title_required": "title은 필수입니다",
		"backend.peer_messages.reply_id": "reply_to는 유효한 피어 메시지 ID여야 합니다",
		"backend.peer_messages.message_missing": "메시지가 더 이상 존재하지 않습니다.",
		"backend.peer_messages.message_project_session": "이 메시지는 세션에 연결되어 있으며, 프로젝트는 해당 세션을 따릅니다.",
		"backend.peer_messages.project_not_found": "프로젝트를 찾을 수 없습니다.",
		"backend.peer_messages.peer_broken": "이 피어는 더 이상 메시지를 받지 않습니다. 사용자에게 설정 › 피어에서 확인하도록 요청하십시오.",
		"backend.peer_messages.peer_not_active": "이 피어 관계는 활성 상태가 아닙니다.",
		"backend.peer_messages.peer_origin_changed": "이 피어는 다른 로컬 주소에서 페어링되었습니다. 사용자에게 다시 연결하도록 요청하십시오.",
		"backend.peer_messages.attachments_conflict": "attachments는 images 또는 documents와 함께 사용할 수 없습니다",
		"backend.peer_messages.attachments_list": "attachments는 목록이어야 합니다",
		"backend.peer_messages.attachment_entry": "첨부 항목의 형식이 올바르지 않습니다",
		"backend.peer_messages.payload_object": "payload는 객체여야 합니다",
		"backend.peer_messages.text_required": "text는 필수입니다",
		"backend.peer_messages.attachment_base64": "첨부 데이터가 올바른 base64가 아닙니다",
		"backend.peer_messages.attachment_missing": "첨부 파일을 찾을 수 없습니다",
		"backend.peer_messages.rejected_attachments": "원격 인스턴스가 메시지를 거부했습니다. 첨부 파일을 받기에는 너무 오래된 버전일 수 있습니다.",
		"backend.peer_messages.too_large": "원격 인스턴스 또는 앞단의 프록시가 메시지 크기를 거부했습니다.",
		"backend.peer_messages.rejected": "원격 인스턴스가 메시지를 거부했습니다.",
		"backend.peer_messages.message_id_invalid": "message_id는 유효한 피어 메시지 ID여야 합니다",
		"backend.peer_messages.peer_required": "peer는 필수입니다",
		"backend.peer_messages.reply_unknown": "선택한 피어에 이 ID의 메시지가 없습니다.",
		"backend.peer_messages.peer_missing": "피어가 더 이상 존재하지 않습니다.",
		"backend.peer_messages.message_id_used": "이 메시지 ID는 이 피어에 이미 사용 중입니다.",
		"backend.peer_messages.not_inbound": "이 메시지는 수신 메시지가 아닙니다.",
		"backend.peer_messages.attachments_purged": "이 메시지의 첨부 파일은 삭제되었습니다.",
		"backend.peer_messages.already_delivered": "이 메시지는 이미 전달되었습니다.",
		"backend.peer_messages.target_session_missing": "대상 세션을 찾을 수 없습니다.",
		"backend.peer_messages.not_delivered_inbound": "이 메시지는 전달된 수신 메시지가 아닙니다.",
		"backend.peer_messages.title_limit": "title이 {max}자를 초과합니다",
		"backend.peer_messages.peer_not_found": "ID 또는 정확한 이름이 {peer}인 피어가 없습니다.",
		"backend.peer_messages.delivery_failed": "메시지를 피어에 전달할 수 없습니다({detail}).",
		"backend.peer_messages.already_done": "이 메시지는 이미 완료되었습니다.",
		"backend.peer_messages.already_refused": "이 메시지는 이미 거절되었습니다.",
		"backend.peer_messages.too_large_attachments": "원격 인스턴스 또는 앞단의 프록시가 메시지 크기를 거부했습니다. 구버전 인스턴스는 첨부 파일 자체를 거부하기도 합니다.",
		"backend.peer_messages.peer_rejected_token": "이 피어는 더 이상 메시지를 받지 않습니다(해지되었거나 연결할 수 없음). 사용자에게 설정 › 피어에서 관계를 확인하도록 요청하십시오.",
		"backend.peer_messages.encoded_too_large": "메시지(텍스트와 첨부 파일)는 인코딩 후 {size}이며, 한도는 {limit}입니다. 더 큰 파일은 파일 저장 서비스에 올리고 URL을 메시지 텍스트에 넣으십시오.",
		"backend.peer_messages.retry_not_found": "피어 메시지를 찾을 수 없습니다.",
		"backend.peer_messages.retry_not_failed": "전송에 실패한 보낸 메시지만 다시 보낼 수 있습니다.",
		"backend.peer_messages.retry_purged": "이 메시지의 첨부 파일이 삭제되었습니다. 다시 보낼 수 없습니다.",
		"backend.peer_messages.retry_unknown_message": "내가 보낸 메시지 중에 이 ID의 메시지가 없습니다.",
		"backend.peer_messages.retry_ambiguous_message": "여러 피어에 이 메시지 ID가 있습니다. 피어를 지정하십시오.",
		"backend.shares.inline_boolean": "include_inline_artifacts는 boolean이어야 합니다",
		"backend.shares.invalid_mode": "mode는 'snapshot' 또는 'live'여야 합니다",
		"backend.shares.frozen_integer": "frozen_at_line은 정수여야 합니다",
		"backend.shares.artifact_missing": "아티팩트 파일을 찾을 수 없습니다",
		"backend.shares.not_ready": "세션 메타데이터 계산이 대기 중입니다. 계산이 끝난 후 다시 시도하십시오.",
		"backend.shares.export_interrupted": "공유를 변경하면 준비된 인라인 내보내기가 무효화됩니다.",
		"backend.shares.export_failed": "인라인 아티팩트 내보내기에 실패했습니다.",
		"backend.shares.session_required": "session은 필수입니다",
		"backend.shares.bookmark_required": "bookmark는 필수입니다",
		"backend.shares.snapshot_required": "스냅샷 공유만 다시 고정됩니다",
		"backend.shares.unknown_options": "알 수 없는 옵션 키: {keys}",
		"backend.shares.display_mode": "{modes} 중 하나여야 합니다",
		"backend.shares.artifact_too_large": "아티팩트 디렉터리가 너무 커서 공유할 수 없습니다({size} MB > 200 MB)",
		"backend.shares.unknown_kind": "알 수 없는 종류: {kind}",
		"backend.shares.invalid_expiry": "expires_at({value})이 올바르지 않습니다: ISO 8601 형식의 날짜-시간을 사용하십시오. 예: 2026-12-31T23:59:00+00:00",
		"backend.questions.invalid": "질문 응답이 올바르지 않습니다.",
		"backend.questions.not_admitted": "이 질문 응답은 접수되지 않았습니다. 수정한 뒤 다시 전송하십시오.",
		"backend.questions.stale": "질문이 변경되었습니다. 현재 질문을 확인하고 다시 시도하십시오.",
		"backend.timeline.integer": "{name}은 정수여야 합니다. 받은 값: {value}.",
		"backend.timeline.cursor_format": "before는 '{'<'}occurred_at{'>'},{'<'}id{'>'}' 형식이어야 합니다.",
		"backend.timeline.cursor_timestamp": "before의 타임스탬프를 읽을 수 없습니다: {timestamp}.",
		"backend.timeline.cursor_timezone": "before에는 UTC 오프셋 또는 Z가 있어야 합니다.",
		"backend.timeline.cursor_range": "before의 타임스탬프가 범위를 벗어났습니다: {timestamp}.",
		"backend.timeline.cursor_id_range": "before ID가 범위를 벗어났습니다.",
		"backend.timeline.unknown_filter": "알 수 없는 {name} 값: {values}.",
		"backend.timeline.unknown_view": "알 수 없는 보기: {view}.",
		"backend.timeline.limit_minimum": "limit은 1 이상이어야 합니다.",
		"backend.timeline.cursor_conflict": "before와 after_id는 함께 사용할 수 없습니다.",
		"backend.timeline.after_range": "after_id는 0에서 2**63 - 1 사이여야 합니다.",
		"backend.timeline.include_muted": "include_muted는 0 또는 1이어야 합니다.",
		"backend.timeline.turns_below": "turns_below는 0 또는 1이어야 합니다.",
		"backend.timeline.include_hidden_received": "include_hidden_received는 0 또는 1이어야 합니다.",
		"backend.timeline.include_hidden_received_muted": "include_hidden_received=1에는 include_muted=1이 필요합니다.",
		"backend.timeline.ending_ids_range": "ending_ids는 2**63 - 1 이하의 양수 ID를 포함해야 합니다.",
		"backend.timeline.ending_ids_limit": "ending_ids는 최대 100개의 서로 다른 ID를 포함해야 합니다.",
		"backend.sessions.hide_top_level": "최상위 세션(type=SESSION)만 숨길 수 있습니다. 받은 값: type={type}.",
		"backend.hidden.unsupported_provider": "--hidden은 공급자 {provider}에서 지원되지 않습니다. 이 공급자에는 비대화형 권한 모드가 구성되어 있지 않습니다.",
		"backend.hidden.permission_mode": "--hidden에는 비대화형 permission_mode가 필요합니다. 공급자 {provider}에서 허용하는 값: {modes}. 받은 값: {mode}.",
		"backend.hidden.question_widget": "--hidden은 question_widget=True와 함께 사용할 수 없습니다. 재정의하려면 --no-question-widget을 전달하십시오.",
		"backend.attachments.method_not_allowed": "허용되지 않는 메서드입니다",
		"backend.attachments.internal_error": "내부 서버 오류",
		"backend.attachments.invalid_ref": "잘못된 첨부 파일 참조",
		"backend.attachments.cancel_failed": "이 첨부 파일의 업로드를 취소할 수 없습니다",
		"backend.attachments.remove_failed": "첨부 파일을 제거할 수 없습니다",
		"backend.attachments.refs_expected": "첨부 파일 참조 목록을 기대했습니다(bucket과 id가 있는 ref).",
		"backend.attachments.touch_expected": "첨부 파일 참조와 holder 'draft' 또는 'snapshot'을 기대했습니다.",
		"backend.attachments.peer_large_file_hint": "더 큰 파일은 파일 저장 서비스에 올리고 URL을 메시지 텍스트에 넣으십시오.",
		"backend.attachments.peer_too_large": "첨부한 파일의 인라인 데이터가 총 {size}이며, 한도는 {limit}입니다. 더 큰 파일은 파일 저장 서비스에 올리고 URL을 메시지 텍스트에 넣으십시오.",
		"backend.projects.invalid_default_provider": "잘못된 default_provider: {provider}",
		"backend.projects.defaults_object": "default_agent_settings는 객체 또는 null이어야 합니다",
		"backend.projects.defaults_unknown_provider": "default_agent_settings에 알 수 없는 공급자가 있습니다: {provider}",
		"backend.projects.defaults_bundle_object": "default_agent_settings[{provider}]는 객체여야 합니다",
		"backend.projects.defaults_untrusted_mode": "{provider}의 permission_mode_if_untrusted가 올바르지 않습니다: {value}",
		"backend.projects.defaults_unknown_field": "알 수 없는 에이전트 설정 필드: {field}",
		"backend.common.methodNotAllowed": "허용되지 않는 메서드입니다",
		"backend.common.invalidJson": "잘못된 JSON",
		"backend.common.bodyObject": "본문은 JSON 객체여야 합니다",
		"backend.common.authenticationRequired": "인증이 필요합니다",
		"backend.auth.noPassword": "비밀번호가 구성되지 않았습니다",
		"backend.auth.invalidPassword": "비밀번호가 올바르지 않습니다",
		"backend.androidPush.invalidRegistration": "Android 알림 등록이 올바르지 않습니다.",
		"backend.androidPush.renewSignIn": "Android 알림을 갱신하려면 다시 로그인하십시오.",
		"backend.uploads.requestTooLarge": "요청 본문이 너무 큽니다",
		"backend.uploads.sizeInteger": "'size'는 음이 아닌 정수여야 합니다",
		"backend.uploads.filenameString": "'filename'은 문자열이어야 합니다",
		"backend.uploads.composerEndpoint": "입력창 업로드는 POST /api/uploads/로만 생성할 수 있습니다",
		"backend.uploads.composerTarget": "입력창 오리진에서는 'target_dir'과 'root'가 없어야 합니다",
		"backend.uploads.targetString": "'target_dir'은 문자열이어야 합니다",
		"backend.uploads.rootString": "'root'는 문자열 또는 null이어야 합니다",
		"backend.uploads.originObject": "'origin'은 객체여야 합니다",
		"backend.uploads.originPanel": "'origin.panel'은 'files', 'artifacts' 또는 'composer'여야 합니다",
		"backend.uploads.composerKey": "입력창 오리진에서 'origin.key'는 '{'<'}bucket{'>'}/{'<'}attachment id{'>'}' 형식이어야 합니다",
		"backend.uploads.emptyFilename": "파일 이름이 비어 있습니다",
		"backend.uploads.forbiddenFilename": "파일 이름에 허용되지 않는 문자가 있습니다",
		"backend.uploads.invalidFilename": "파일 이름이 올바르지 않습니다",
		"backend.uploads.targetNotWritable": "대상 디렉터리에 쓸 수 없습니다",
		"backend.uploads.targetNotAllowed": "대상 디렉터리가 허용되지 않습니다",
		"backend.uploads.filenameTooLong": "대상 디렉터리에 비해 파일 이름이 너무 깁니다",
		"backend.uploads.diskSpace": "디스크 공간이 부족합니다",
		"backend.uploads.targetDiskSpace": "대상 디렉터리의 디스크 공간이 부족합니다",
		"backend.uploads.directoryNotFound": "디렉터리를 찾을 수 없습니다",
		"backend.uploads.attachmentRemoved": "첨부 파일이 제거되었습니다",
		"backend.uploads.cancelPrevious": "이 첨부 파일의 이전 업로드를 취소할 수 없습니다",
		"backend.uploads.absoluteTarget": "'target_dir'은 절대 경로여야 합니다",
		"backend.uploads.offsetInteger": "Upload-Offset은 음이 아닌 정수여야 합니다",
		"backend.uploads.internalError": "내부 서버 오류",
		"backend.summaries.requestTooLong": "요청이 너무 길어 전송할 수 없습니다",
		"backend.summaries.savedMissing": "저장된 요약이 존재하지 않습니다",
		"backend.summaries.sourcesRequired": "본문에 'sources'가 있어야 합니다",
		"backend.summaries.openFields": "본문에는 'source'와 선택 사항인 'regenerate', 'start'가 있어야 합니다",
		"backend.summaries.sourceObject": "'source'는 객체여야 합니다",
		"backend.summaries.temporarySource": "임시 소스에는 텍스트와 지원되는 용도가 필요합니다",
		"backend.summaries.invalidModel": "요약 모델이 올바르지 않습니다",
		"backend.summaries.nativeMessage": "소스가 네이티브 어시스턴트 메시지가 아닙니다",
		"backend.summaries.assistantMessage": "소스가 어시스턴트 메시지가 아닙니다",
		"backend.summaries.snapshotMessage": "소스가 어시스턴트 메시지 스냅샷이 아닙니다",
		"backend.summaries.eventMissing": "소스 이벤트가 존재하지 않습니다",
		"backend.summaries.objectSource": "소스는 객체여야 합니다",
		"backend.summaries.chatSource": "채팅 소스에는 session_id와 양수 line_num이 필요합니다",
		"backend.summaries.sourceShape": "소스는 채팅 메시지, 타임라인 스냅샷 또는 임시 텍스트를 지정해야 합니다",
		"backend.summaries.sessionMissing": "소스 세션이 존재하지 않습니다",
		"backend.summaries.sourcesLimit": "'sources'는 최대 100개의 소스 목록이어야 합니다",
		"backend.summaries.referenceObject": "요약 참조는 객체여야 합니다",
		"backend.summaries.savedId": "'saved_id'는 양의 정수여야 합니다",
		"backend.summaries.resultHash": "'result_hash'는 저장된 결과 지문이어야 합니다",
		"backend.summaries.oneReference": "요약에는 참조가 정확히 하나 필요합니다",
		"backend.summaries.reconstructSource": "'source'가 요약을 재구성해야 합니다",
		"backend.summaries.temporaryReference": "임시 요약 참조가 올바르지 않습니다",
		"backend.summaries.frozenSource": "요약 소스에는 고정된 소스 키, 소스 해시, 정책 키가 필요합니다",
		"backend.summaries.resultRequiresSaved": "'result_hash'에는 'saved_id'가 필요합니다",
		"backend.summaries.handleId": "'handle_id'는 비어 있지 않은 핸들이어야 합니다",
		"backend.tts.audioGone": "오디오를 더 이상 사용할 수 없습니다",
		"backend.tts.audioCut": "오디오가 끝나기 전에 중지되었습니다",
		"backend.tts.textTooLong": "텍스트가 너무 길어 전송할 수 없습니다",
		"backend.tts.speedNumber": "'speed'는 유한한 양수여야 합니다",
		"backend.tts.textRequired": "'text'는 비어 있지 않은 문자열이어야 합니다",
		"backend.tts.modelRequired": "'model'은 비어 있지 않은 문자열이어야 합니다",
		"backend.tts.summaryReference": "요약에는 텍스트나 구성 테스트 없이 참조가 정확히 하나 필요합니다",
		"backend.tts.summarySavedId": "'saved_summary_id'는 양의 정수여야 합니다",
		"backend.tts.summaryFingerprint": "'summary_result_hash'는 저장된 결과 지문이어야 합니다",
		"backend.tts.summaryHashRequiresSaved": "'summary_result_hash'에는 'saved_summary_id'가 필요합니다",
		"backend.tts.summaryHandle": "'summary_id'는 비어 있지 않은 핸들이어야 합니다",
		"backend.tts.scriptId": "'script_id'는 비어 있지 않은 문자열이어야 합니다",
		"backend.tts.configMatches": "'config_id'는 'script_id'와 같아야 합니다",
		"backend.tts.summarySavedGone": "저장된 요약을 더 이상 사용할 수 없습니다",
		"backend.tts.summaryChanged": "저장된 요약이 변경되었습니다. 읽기 전에 새로 고침하십시오.",
		"backend.tts.summaryGone": "요약을 더 이상 사용할 수 없습니다",
		"backend.tts.failed": "음성 읽기에 실패했습니다",
		"backend.tts.nothingToRead": "이 텍스트에는 소리 내어 읽을 내용이 없습니다",
		"backend.tts.configNotSaved": "이 구성은 아직 저장되지 않았습니다. 다시 시도하십시오",
		"backend.tts.configNotValidated": "이 스크립트 구성은 검증되지 않았습니다. 설정에서 다시 테스트하십시오",
		"backend.tts.scriptMissing": "이 스크립트 구성이 존재하지 않습니다",
		"backend.tts.pcmRateRequired": "이 스크립트 구성에는 PCM용 샘플 레이트가 필요합니다",
		"backend.tts.commandMissing": "이 스크립트 구성에는 명령이 없습니다",
		"backend.tts.openrouterTimeout": "OpenRouter가 제때 응답하지 않았습니다",
		"backend.tts.openrouterUnreachable": "OpenRouter에 연결할 수 없습니다",
		"backend.tts.summaryStopped": "요약이 끝나기 전에 중지되었습니다",
		"backend.tts.stopped": "음성 읽기가 중지되었습니다",
		"backend.tts.partFormatChanged": "텍스트의 두 부분 사이에서 오디오 형식이 변경되었습니다",
		"backend.auth.rateLimited": "시도가 너무 많습니다. {seconds}초 후에 다시 시도하십시오.",
		"backend.auth.remotePasswordRequired": "원격 접근에는 비밀번호가 필요합니다.",
		"backend.sharing.hostRequired": "설정 → 공유에서 공유 호스트를 먼저 구성하십시오.",
		"backend.summaries.gone": "요약을 더 이상 사용할 수 없습니다",
		"backend.summaries.savedGone": "저장된 요약을 더 이상 사용할 수 없습니다",
		"backend.summaries.changed": "저장된 요약이 변경되었습니다. 읽기 전에 새로 고침하십시오.",
		"backend.summaries.noMatch": "일치하는 요약이 없습니다",
		"backend.summaries.sourceChanged": "요약 소스가 변경되었습니다. 읽기 전에 새로 고침하십시오.",
		"backend.summaries.reason.failed": "요약을 생성할 수 없습니다",
		"backend.summaries.reason.no_provider": "사용 가능한 요약 공급자가 없습니다",
		"backend.summaries.reason.stalled": "요약 공급자가 응답을 중단했습니다",
		"backend.summaries.reason.empty": "요약 공급자가 텍스트를 반환하지 않았습니다",
		"backend.summaries.reason.too_short": "소스가 너무 짧아 요약을 만들 수 없습니다",
		"backend.summaries.reason.incomplete": "소스 메시지가 완전하지 않습니다",
		"backend.summaries.reason.unavailable": "요약을 사용할 수 없습니다",
		"backend.tts.fieldString": "'{field}'는 문자열이어야 합니다",
		"backend.tts.originChoices": "'origin'은 다음 중 하나여야 합니다: {choices}",
		"backend.tts.formatChoices": "'response_format'은 다음 중 하나여야 합니다: {choices}",
		"backend.tts.apiKeyRequired": "TWICC_OPENROUTER_API_KEY가 설정되지 않았습니다. {path}에 추가하고 TwiCC를 다시 시작하십시오.",
		"backend.uploads.clientIdLength": "'client_id'는 최대 {limit}자인 비어 있지 않은 문자열이어야 합니다",
		"backend.uploads.fingerprintLength": "'fingerprint'는 최대 {limit}자인 비어 있지 않은 문자열이어야 합니다",
		"backend.uploads.originKeyLength": "'origin.key'는 최대 {limit}자인 문자열이어야 합니다",
		"backend.uploads.reservedPrefix": "'{prefix}'로 시작하는 파일 이름은 예약되어 있습니다",
		"backend.uploads.filenameBytes": "파일 이름이 {limit}바이트를 초과합니다",
		"backend.uploads.contentType": "Content-Type은 {contentType}이어야 합니다",
		"backend.uploads.excessBytes": "본문에 남은 {remaining}바이트보다 많은 데이터가 있습니다",
		"backend.uploads.tusVersion": "Tus-Resumable: {version}이 필요합니다",
		"backend.uploads.prepareAttachment": "첨부 파일을 준비할 수 없습니다",
		"backend.uploads.createFailed": "업로드를 생성할 수 없습니다",
		"backend.uploads.stagingLost": "staging 파일을 잃어버렸습니다",
		"backend.uploads.expired": "만료되었습니다",
		"backend.uploads.recoveryFailed": "복구에 실패했습니다",
		"backend.uploads.targetGone": "대상 디렉터리가 더 이상 존재하지 않습니다",
		"backend.uploads.noFreeFilename": "대상 디렉터리에 사용 가능한 파일 이름이 없습니다",
		"backend.uploads.targetRefused": "대상 디렉터리가 파일을 거부했습니다",
		"backend.uploads.crossDevice": "예기치 않은 오류: 대상 디렉터리 안에서 cross-device 링크가 발생했습니다",
		"backend.uploads.targetRefusedDetail": "대상 디렉터리가 파일을 거부했습니다: {detail}",
		"backend.uploads.unexpectedDetail": "예기치 않은 오류: {detail}",
		"backend.uploads.readStaging": "staging 파일을 읽을 수 없습니다: {detail}",
		"backend.uploads.syncStaging": "staging 파일을 동기화할 수 없습니다: {detail}",
		"backend.uploads.invalidTarget": "대상 디렉터리가 올바르지 않습니다",
		"backend.uploads.invalidAttachment": "잘못된 첨부 파일 참조",
		"backend.uploads.attachmentTarget": "대상 디렉터리가 첨부 파일의 디렉터리가 아닙니다",
		"backend.uploads.validateTarget": "대상 디렉터리를 검증할 수 없습니다",
		"backend.tts.scriptStart": "스크립트를 시작할 수 없습니다",
		"backend.tts.scriptStalled": "스크립트가 오디오 전송을 중단했습니다",
		"backend.tts.scriptAudioLarge": "스크립트 오디오가 너무 큽니다",
		"backend.tts.scriptOutputPath": "스크립트 출력이 하나의 절대 경로가 아닙니다",
		"backend.tts.scriptPathReused": "스크립트가 같은 경로를 두 번 반환했습니다",
		"backend.tts.scriptUnreadable": "스크립트 파일을 읽을 수 없습니다",
		"backend.tts.scriptExit": "스크립트가 실패했습니다(종료 상태 {status})",
		"backend.tts.scriptSignal": "스크립트가 신호 {signal}로 중지되었습니다",
		"backend.tts.audioExpired": "오디오가 재생 전에 만료되었습니다",
		"backend.tts.authenticationExpired": "인증이 만료되었습니다. TwiCC를 열고 다시 로그인하십시오.",
		"backend.tts.sessionLost": "음성 읽기가 중지되었습니다. 재생을 시작하거나 타임라인 읽기를 다시 켜십시오.",
		"backend.tts.invalidCommand": "음성 읽기를 시작할 수 없습니다. 페이지를 다시 로드하고 다시 시도하십시오.",
		"backend.tts.scopeUnavailable": "타임라인 읽기가 중지되었습니다. 다른 타임라인을 선택하십시오.",
		"backend.tts.catchupIncomplete": "일부 메시지를 불러오지 못했습니다. 타임라인 읽기를 다시 켜십시오.",
		"backend.tts.configurationUnavailable": "음성 읽기를 사용할 수 없습니다. 활성 구성을 확인하십시오.",
		"backend.artifacts.unsupportedScheme": "지원하지 않는 URL 스킴: {scheme}",
		"backend.artifacts.missingHost": "URL에 호스트가 없습니다",
		"backend.artifacts.invalidUrl": "잘못된 URL",
		"backend.peer.remote.already_related": "원격 인스턴스에 이미 이 주소의 피어 관계가 있습니다.",
		"backend.peer.remote.ambiguous_peer": "원격 인스턴스에 이 주소의 피어가 여러 개 있습니다.",
		"backend.peer.remote.bad_state": "원격 인스턴스가 현재 상태에서는 이 요청을 적용할 수 없습니다.",
		"backend.peer.remote.invalid_payload": "원격 인스턴스가 요청 데이터를 거부했습니다.",
		"backend.peer.remote.reconnect_in_progress": "원격 인스턴스에 이미 다른 다시 연결 요청이 대기 중입니다.",
		"backend.peer.remote.too_many_pending": "원격 인스턴스에 대기 중인 피어 요청이 너무 많습니다.",
		"backend.peer.remote.unknown_token": "원격 인스턴스가 피어 자격 증명을 거부했습니다.",
		"backend.tts.notMp3": "스크립트 출력이 MP3가 아닙니다",
		"backend.tts.notWav": "스크립트 출력이 WAV가 아닙니다",
		"backend.tts.wav16bit": "스크립트 WAV가 16비트 PCM이 아닙니다",
		"backend.tts.wavFormat": "스크립트 WAV의 샘플 레이트 또는 채널 수를 지원하지 않습니다",
		"backend.tts.noAudio": "스크립트가 오디오를 출력하지 않았습니다",
		"backend.tts.chooseMp3": "스크립트 출력이 MP3로 보입니다: MP3를 선택하십시오",
		"backend.tts.chooseWav": "스크립트 출력이 WAV로 보입니다: WAV를 선택하십시오",
		"backend.tts.oggUnsupported": "스크립트 출력이 Ogg 오디오로 보입니다. TwiCC는 이 형식을 재생하지 않습니다",
		"backend.tts.flacUnsupported": "스크립트 출력이 FLAC 오디오로 보입니다. TwiCC는 이 형식을 재생하지 않습니다",
		"backend.tts.mp4Unsupported": "스크립트 출력이 MP4 오디오로 보입니다. TwiCC는 이 형식을 재생하지 않습니다",
		"backend.tts.openrouterStatus": "OpenRouter가 HTTP {status}를 반환했습니다",
		"backend.tts.provider400Hint": "공급자가 400을 반환했습니다. 모델, 음성, 형식, 텍스트 길이를 확인하십시오.",
		"backend.summaries.booleanField": "'{field}' 값은 boolean이어야 합니다",
		"backend.peer.resolutionStatus": "resolve_reply_to는 \"done\" 또는 \"refused\"여야 합니다",
		"backend.peer.resolutionReply": "resolve_reply_to에는 reply_to가 필요합니다",
		"backend.peer.projectType": "project_id는 문자열 또는 null이어야 합니다",
		"backend.peer.sessionRequired": "session_id가 필요합니다",
		"backend.sharing.rangeRequired": "'range' 쿼리 매개변수가 하나 이상 필요합니다",
		"backend.tts.adaptationStopped": "텍스트 변환이 끝나기 전에 중단되었습니다",
		"backend.tts.eventIdsRange": "event_ids에는 2**63 - 1 이하의 양수 ID만 포함해야 합니다.",
		"backend.tts.eventIdsLimit": "event_ids에는 서로 다른 ID를 최대 100개까지 포함할 수 있습니다.",
		"backend.peer.immutableAddress": "피어 주소는 변경할 수 없습니다. 새 주소로 새 페어링을 만드십시오.",
		"backend.peer.replyNotInbound": "응답한 메시지가 수신 메시지가 아닙니다.",
		"backend.mcp.admissionLimits": "OAuth 승인 한도가 반복적으로 초과되었습니다",
		"backend.mcp.admissionTraffic": "비정상적으로 많은 OAuth 승인 트래픽",
		"backend.mcp.admissionCapacity": "OAuth 승인 용량에 도달했습니다",
		"backend.mcp.requestExpired": "요청이 더 이상 대기 중이 아닙니다.",
		"backend.mcp.verificationMismatch": "인증 코드가 일치하지 않습니다.",
		"backend.mcp.ownerRequired": "소유자 인증이 필요합니다.",
		"backend.mcp.ownerHeader": "소유자 요청 헤더가 필요합니다.",
		"backend.mcp.expectedObject": "객체여야 합니다",
		"backend.mcp.nameLength": "이름은 최대 80자여야 합니다.",
		"backend.mcp.protectionActive": "자동 보호가 아직 활성화되어 있습니다.",
		"backend.mcp.unknownAction": "알 수 없는 액션",
		"backend.uploads.notFound": "찾을 수 없음",
		"backend.summaries.reason.off": "요약 생성이 비활성화되어 있습니다",
		"backend.summaries.reason.refused": "요약 요청이 거절되었습니다. 키와 크레딧을 확인하십시오",
		"share.pageTitle.recent": "TwiCC - 공유받은 항목",
		"share.pageTitle.artifactWithTitle": "TwiCC - 공유된 아티팩트 - {title}",
		"share.pageTitle.artifact": "TwiCC - 공유된 아티팩트",
		"share.pageTitle.sessionWithTitle": "TwiCC - 공유된 세션 - {title}",
		"share.pageTitle.session": "TwiCC - 공유된 세션",
		"artifacts.pageTitle": "아티팩트",
		"backend.providers.title_empty": "제목은 비워 둘 수 없습니다",
		"backend.providers.title_too_long": "제목은 {limit}자 이하여야 합니다",
		"backend.providers.usage_file_unsupported": "이 공급자는 파일에서 사용량 읽기를 지원하지 않습니다",
		"backend.providers.disabled": "{provider} 공급자가 비활성화되어 있습니다",
		"backend.file_content.archive_too_many_entries": "이 아카이브는 항목이 너무 많아 나열할 수 없습니다 (최대 {maximum}개)",
		"backend.file_content.archive_too_large": "이 아카이브가 너무 커서 나열할 수 없습니다",
		"backend.file_content.archive_compressed_too_large": "압축된 아카이브가 너무 커서 나열할 수 없습니다 (최대 {maximum} MB)",
		"backend.file_content.archive_encrypted": "이 아카이브의 파일 목록이 암호화되어 있습니다",
		"backend.file_content.archive_unsupported": "지원하지 않는 아카이브 형식",
		"backend.file_content.archive_read_failed": "이 아카이브를 읽을 수 없습니다",
		"backend.file_content.spreadsheet_too_large": "이 시트가 너무 커서 표시할 수 없습니다",
		"backend.file_content.spreadsheet_read_failed": "이 스프레드시트를 읽을 수 없습니다",
		"backend.file_content.spreadsheet_encrypted": "이 스프레드시트는 비밀번호로 보호되어 있습니다",
		"backend.file_content.document_too_large": "이 문서가 너무 커서 표시할 수 없습니다",
		"backend.file_content.document_read_failed": "이 문서를 읽을 수 없습니다",
		"backend.file_content.document_encrypted": "이 문서는 비밀번호로 보호되어 있습니다",
		"backend.file_content.path_missing": "경로를 찾을 수 없음",
		"backend.file_content.read_failed": "파일을 읽을 수 없습니다",
		"backend.file_content.table_parse_failed": "표를 해석할 수 없습니다: {detail}",
		"backend.file_content.file_missing": "파일을 찾을 수 없음",
		"backend.file_content.invalid_name": "잘못된 이름",
		"backend.file_content.parent_missing": "상위 디렉터리를 찾을 수 없음",
		"backend.file_content.permission_denied": "권한이 없습니다",
		"backend.file_content.name_exists": "같은 이름의 파일 또는 디렉터리가 이미 있습니다",
		"backend.file_content.source_missing": "원본을 찾을 수 없음",
		"backend.file_content.destination_missing": "대상 디렉터리를 찾을 수 없음",
		"backend.file_content.same_directory": "원본이 이미 이 디렉터리에 있습니다",
		"backend.file_content.source_permission_denied": "원본 디렉터리에 대한 권한이 없습니다",
		"backend.file_content.destination_permission_denied": "대상 디렉터리에 대한 권한이 없습니다",
		"backend.file_content.move_into_self": "디렉터리를 자기 자신 안으로 이동할 수 없습니다",
		"backend.file_content.file_too_large": "파일이 너무 큽니다 ({size} MB, 최대 {maximum} MB)",
		"backend.file_content.content_too_large": "콘텐츠가 너무 큽니다 ({size} MB, 최대 {maximum} MB)",
		"backend.file_content.destination_exists": "대상 디렉터리에 '{name}' 항목이 이미 있습니다",
		"backend.file_content.write_file_failed": "파일을 쓸 수 없습니다: {detail}",
		"backend.file_content.create_failed": "생성할 수 없습니다: {detail}",
		"backend.file_content.move_failed": "이동할 수 없습니다: {detail}",
		"backend.file_content.rename_failed": "이름을 변경할 수 없습니다: {detail}",
		"backend.file_content.delete_failed": "삭제할 수 없습니다: {detail}",
		"backend.usage.directory_missing": "디렉터리가 없습니다: {path}",
		"backend.usage.directory_not_writable": "디렉터리에 쓸 수 없습니다: {path}",
		"backend.usage.valid_dump_path": "유효한 dump 경로",
		"backend.usage.file_missing": "파일을 찾을 수 없음",
		"backend.usage.object_required": "JSON 루트는 객체여야 합니다",
		"backend.terminal.path_required": "파일 경로가 제공되지 않았습니다",
		"backend.terminal.file_missing": "파일을 찾을 수 없음",
		"backend.terminal.file_not_readable": "파일을 읽을 수 없습니다",
		"backend.terminal.valid_config": "유효한 tmux 설정",
		"backend.usage.read_failed": "파일을 읽을 수 없습니다: {detail}",
		"backend.usage.invalid_json": "잘못된 JSON: {detail}",
		"backend.git.not_installed": "Git이 설치되어 있지 않거나 PATH에 없습니다",
		"backend.git.unexpected_show_output": "예상하지 못한 git show 출력 형식",
		"backend.git.read_failed": "파일을 읽을 수 없습니다",
		"backend.git.file_too_large": "파일이 너무 큽니다",
		"backend.git.path_outside_repository": "경로가 저장소 밖에 있습니다",
		"backend.git.git_show_timeout": "Git show 시간이 초과되었습니다",
		"backend.git.git_show_failed": "Git show 실패",
		"backend.git.git_show_failed_detail": "Git show 실패: {detail}",
		"backend.git.git_diff-tree_timeout": "Git diff-tree 시간이 초과되었습니다",
		"backend.git.git_diff-tree_failed": "Git diff-tree 실패",
		"backend.git.git_diff-tree_failed_detail": "Git diff-tree 실패: {detail}",
		"backend.git.git_log_timeout": "Git log 시간이 초과되었습니다",
		"backend.git.git_log_failed": "Git log 실패",
		"backend.git.git_log_failed_detail": "Git log 실패: {detail}",
		"backend.git.git_add_timeout": "git add 시간이 초과되었습니다",
		"backend.git.git_add_failed": "git add 실패",
		"backend.git.git_add_failed_detail": "git add 실패: {detail}",
		"backend.git.git_restore_staged_timeout": "git restore --staged 시간이 초과되었습니다",
		"backend.git.git_restore_staged_failed": "git restore --staged 실패",
		"backend.git.git_restore_staged_failed_detail": "git restore --staged 실패: {detail}",
		"backend.git.git_restore_timeout": "git restore 시간이 초과되었습니다",
		"backend.git.git_restore_failed": "git restore 실패",
		"backend.git.git_restore_failed_detail": "git restore 실패: {detail}",
		"backend.browser_probe.get_required": "GET이 필요합니다",
		"backend.browser_probe.invalid_url": "잘못된 URL",
		"backend.browser_probe.unresolved_hostname": "호스트 이름을 확인할 수 없습니다",
		"backend.browser_probe.dns_failed": "DNS 조회 실패",
		"backend.browser_probe.blocked_target": "차단된 대상",
		"backend.notifications.invalid_url": "잘못된 Apprise URL",
		"backend.notifications.rejected": "서비스가 알림을 거부했습니다",
		"backend.sessionMove.invalid": "이 이동 요청은 유효하지 않거나 만료되었습니다.",
		"backend.sessionMove.edit": "이 대상에 사용할 유효한 신뢰 설정을 선택하십시오.",
		"backend.sessionMove.challenge": "다시 시도하기 전에 대상 신뢰 설정을 다시 로드하십시오.",
		"backend.sessionMove.target": "사용 가능한 대상 프로젝트를 선택하십시오.",
		"backend.sessionMove.busy": "세션이 사용 중입니다. 다시 시도하기 전에 이동 상태를 확인하십시오.",
		"backend.sessionMove.changed": "세션 또는 대상이 변경되었습니다. 대상을 다시 확인하십시오.",
		"backend.sessionMove.unavailable": "이 세션은 이동할 수 없습니다.",
		"backend.sessionMove.pending": "세션 위치 확인을 기다리는 중입니다.",
		"backend.sessionMove.cancelled": "이동이 취소되었습니다.",
		"backend.sessionMove.held": "대기 중인 메시지가 프로젝트 확정을 기다리고 있습니다.",
		"backend.sessionMove.recovery": "이동 복구를 사용할 수 없습니다. 나중에 다시 시도하십시오.",
		"backend.sessionMove.failed": "세션 이동에 실패했습니다.",
		"backend.sessionMove.outside": "복사 폴더는 대상 디렉터리 안에 있어야 합니다.",
		"backend.sessionMove.folder": "복사 폴더가 대상 디렉터리 안의 사용 가능한 폴더가 아닙니다.",
		"backend.sessionMove.copy": "파일을 복사하지 못했습니다. 세션은 이동하지 않았습니다.",
		"backend.sessionMove.nocopy": "이 세션에는 복사할 파일이 없습니다.",
		"backend.websocket.moveLocationUnconfirmed": "다시 보내기 전에 세션 위치를 확인하십시오.",
		"backend.websocket.send_fields_required": "send_message에는 session_id와 project_id가 필요합니다",
		"backend.websocket.questions_object_required": "async_questions는 객체여야 합니다",
		"backend.websocket.invalid_attachments": "잘못된 첨부 파일",
		"backend.websocket.provider_required": "새 세션에 대한 send_message에는 'provider' 필드가 필요합니다",
		"backend.websocket.questions_require_codex": "질문 응답에는 기존 Codex 세션이 필요합니다",
		"backend.websocket.kill_session_required": "kill_process에는 session_id가 필요합니다",
		"backend.websocket.stop_subagent_fields_required": "stop_subagent에는 session_id와 subagent_id가 필요합니다",
		"backend.websocket.interrupt_session_required": "interrupt_session에는 session_id가 필요합니다",
		"backend.websocket.path_required": "파일 경로가 제공되지 않았습니다",
		"backend.websocket.missing_provider": "공급자가 없습니다",
		"backend.websocket.terminal_context_required": "terminal_context가 없습니다",
		"backend.websocket.terminal_fields_required": "terminal_context 또는 terminal_index가 없습니다",
		"backend.websocket.main_terminal_protected": "기본 터미널은 강제 종료할 수 없습니다",
		"backend.websocket.session_unknown_provider": "세션 {session_id}의 공급자를 알 수 없습니다",
		"backend.websocket.unknown_provider": "알 수 없는 공급자: {provider}",
		"backend.websocket.project_directory_missing": "프로젝트 {project_id}를 찾을 수 없거나 디렉터리가 설정되지 않았습니다",
		"backend.websocket.send_failed": "메시지 전송에 실패했습니다: {detail}",
		"backend.projects.name_length": "이름은 {maximum}자 이하여야 합니다 ({length}자 입력됨).",
		"backend.projects.id_missing": "프로젝트 {project_id}를 찾을 수 없습니다.",
		"backend.projects.duplicate_name": "다른 프로젝트가 이미 이 이름을 사용하고 있습니다.",
		"backend.projects.saved_url_missing": "프로젝트에 저장된 브라우저 URL에 {url} 항목이 없습니다.",
		"backend.workspaces.name_required": "이름은 비울 수 없습니다(공백만 입력해도 안 됩니다).",
		"backend.workspaces.pattern_required": "패턴은 비울 수 없습니다(공백만 입력해도 안 됩니다).",
		"backend.workspaces.name_length": "이름은 {maximum}자 이하여야 합니다 ({length}자 입력됨).",
		"backend.workspaces.duplicate_name": "{name} 이름의 워크스페이스가 이미 있습니다 (id: {id}).",
		"backend.workspaces.invalid_color": "색상은 CSS 16진수 값(#rgb, #rrggbb, #rrggbbaa)이어야 합니다. 입력된 값: {color}.",
		"backend.workspaces.url_required": "{field} 값은 http(s) URL이어야 합니다.",
		"backend.workspaces.url_length": "{field} 값은 2000자 이하여야 합니다.",
		"backend.workspaces.entries_required": "{field} 값은 항목 목록이어야 합니다.",
		"backend.workspaces.entry_object_required": "{field} 값은 객체여야 합니다.",
		"backend.workspaces.entry_url_string": "{field}.url은 문자열이어야 합니다.",
		"backend.workspaces.entry_url_required": "{field}.url은 비울 수 없습니다.",
		"backend.workspaces.duplicate_url": "{field}에 {url} 항목이 두 번 이상 있습니다.",
		"backend.workspaces.entry_label_string": "{field}.label은 문자열 또는 null이어야 합니다.",
		"backend.workspaces.entry_label_length": "{field}.label은 {maximum}자 이하여야 합니다 ({length}자 입력됨).",
		"backend.workspaces.entry_default_boolean": "{field}.default는 boolean이어야 합니다.",
		"backend.workspaces.multiple_defaults": "{field}에서 둘 이상의 항목이 기본값으로 지정되었습니다.",
		"backend.workspaces.string_or_null": "{field} 값은 문자열 또는 null이어야 합니다.",
		"backend.workspaces.flag_required": "{field} 값은 비울 수 없습니다.",
		"backend.workspaces.browser_label_length": "--browser-url-label은 {maximum}자 이하여야 합니다 ({length}자 입력됨).",
		"backend.workspaces.id_missing": "워크스페이스 {id}를 찾을 수 없습니다.",
		"backend.workspaces.saved_url_missing": "워크스페이스에 저장된 브라우저 URL에 {url} 항목이 없습니다.",
		"backend.workspaces.projectless_project": "프로젝트 없는 세션용 프로젝트는 워크스페이스에 속할 수 없습니다.",
		"backend.workspaces.clear_urls_boolean": "clear_browser_urls는 boolean이어야 합니다.",
		"backend.workspaces.add_url_object": "add_browser_url은 객체 또는 null이어야 합니다.",
		"backend.workspaces.add_url_string": "add_browser_url.url은 문자열이어야 합니다.",
		"backend.workspaces.add_url_required": "--add-browser-url은 비울 수 없습니다.",
		"backend.workspaces.add_label_string": "add_browser_url.label은 문자열 또는 null이어야 합니다.",
		"backend.workspaces.add_default_boolean": "add_browser_url.set_default는 boolean이어야 합니다.",
		"backend.file_tree.path_required": "'path' 쿼리 매개변수가 없습니다",
		"backend.file_tree.path_outside_allowed": "경로가 허용된 디렉터리 밖에 있습니다",
		"backend.file_tree.directory_missing": "디렉터리를 찾을 수 없음",
		"backend.file_tree.directory_unreadable": "이 디렉터리를 읽을 수 없습니다: {reason}",
		"backend.git.uncommitted_files": "커밋되지 않은 파일",
		"backend.git.commit_files": "커밋 {hash}",
		"backend.updates.stop_then_run": "TwiCC를 정지한 후 다음을 실행하십시오:",
		"backend.updates.stop_run": "TwiCC를 정지하고 다음을 실행하십시오:",
		"backend.updates.source_checkout": "TwiCC를 정지하고 소스 체크아웃을 업데이트한 후 TwiCC를 다시 시작하십시오.",
		"backend.updates.unknown_installation": "TwiCC를 정지하고 설치에 사용한 패키지 관리자로 업데이트한 후 다시 시작하십시오.",
		"backend.updates.restart": "그런 다음 TwiCC를 다시 시작하십시오.",
		"backend.git.worktree_add_failed": "git worktree add 실패",
		"backend.file_tree.session_not_found": "세션을 찾을 수 없습니다",
		"backend.request.invalid_json": "잘못된 JSON",
		"backend.request.method_not_allowed": "허용되지 않는 메서드",
		"backend.projects.directory_required": "directory가 필요합니다",
		"backend.projects.directory_absolute": "디렉터리는 절대 경로여야 합니다",
		"backend.projects.path_not_directory": "경로가 존재하지만 디렉터리가 아닙니다",
		"backend.projects.directory_missing": "디렉터리가 없습니다",
		"backend.projects.directory_exists": "이 디렉터리에 대한 프로젝트가 이미 있습니다",
		"backend.projects.name_too_long": "이름은 25자 이하여야 합니다",
		"backend.projects.name_exists": "이 이름의 프로젝트가 이미 있습니다",
		"backend.projects.no_directory": "프로젝트에 스캔할 디렉터리가 없습니다",
		"backend.projects.not_found": "프로젝트를 찾을 수 없습니다",
		"backend.projects.not_git_repository": "프로젝트가 Git 저장소가 아닙니다",
		"backend.projects.not_in_git_repository": "프로젝트가 Git 저장소 안에 있지 않습니다",
		"backend.projects.icon.invalid": "잘못되었거나 없는 이미지",
		"backend.projects.icon.too_large": "이미지가 너무 큽니다 (최대 5 MB)",
		"backend.projects.icon.unsupported": "지원하지 않거나 손상된 이미지",
		"backend.request.unknown_action": "알 수 없는 액션",
		"backend.projects.trust.required": "'trusted'가 필요합니다 (true, false, null 중 하나)",
		"backend.projects.trust.invalid": "'trusted'는 true, false, null 중 하나여야 합니다",
		"backend.projects.trust.failed": "신뢰 결정에 실패했습니다",
		"backend.projects.projectless_read_only": "프로젝트 없는 세션용 프로젝트에서는 사용할 수 없습니다.",
		"backend.projects.projectless_directory": "프로젝트는 프로젝트 없는 세션 폴더 자체이거나 그 안에 있을 수 없습니다.",
		"backend.request.provider_required": "provider가 필요합니다.",
		"backend.commands.activation_required": "activation_char가 필요합니다.",
		"backend.commands.activation_single_character": "activation_char는 한 글자여야 합니다.",
		"backend.questions.invalid_session_ids": "잘못된 session_ids",
		"backend.questions.invalid_request_ids": "잘못된 request_ids",
		"backend.sessions.subagents_immutable": "서브에이전트는 수정할 수 없습니다",
		"backend.sessions.sidebar_placement_bad_request": "잘못된 사이드바 배치 요청입니다.",
		"backend.sessions.sidebar_placement_unavailable": "이 사이드바 배치에 있는 세션을 사용할 수 없습니다.",
		"backend.sessions.sidebar_placement_cycle": "이 사이드바 배치는 순환을 만들 수 있습니다.",
		"backend.sessions.archived_ids_invalid": "archived_ids는 문자열 목록이어야 합니다",
		"backend.sessions.archive.older_than_required": "older_than이 필요합니다",
		"backend.request.invalid_scope": "잘못된 범위",
		"backend.sessions.archive.project_required": "scope=project에는 project_id가 필요합니다",
		"backend.sessions.archive.workspace_required": "scope=workspace에는 workspace_id가 필요합니다",
		"backend.sessions.archive.older_than_invalid": "잘못된 older_than 형식",
		"backend.workspaces.not_found": "워크스페이스를 찾을 수 없습니다",
		"backend.sessions.items.range_required": "'range' 쿼리 매개변수가 하나 이상 필요합니다",
		"backend.sessions.items.range_invalid": "유효한 'range' 쿼리 매개변수를 해석할 수 없습니다",
		"backend.workflows.synthesis.required": "meta(객체), templates(배열), script_hash(문자열)가 필요합니다",
		"backend.workflows.already_completed": "실행이 이미 완료되었습니다",
		"backend.workflows.script_changed": "생성 이후 스크립트가 변경되었습니다. 다시 생성하십시오",
		"backend.workflows.build_failed": "실행 중 보기 생성에 실패했습니다",
		"backend.files.outside_root": "경로가 허용된 루트 디렉터리 밖에 있습니다",
		"backend.files.path_absolute": "경로는 절대 경로여야 합니다",
		"backend.files.destination_absolute": "대상 경로는 절대 경로여야 합니다",
		"backend.files.directory_not_found": "디렉터리를 찾을 수 없음",
		"backend.files.parent_not_found": "상위 디렉터리를 찾을 수 없음",
		"backend.files.not_found": "파일을 찾을 수 없음",
		"backend.files.invalid_kind": "잘못된 'kind' 필드",
		"backend.git.repository_not_found": "Git 저장소를 찾을 수 없습니다",
		"backend.git.invalid_path": "잘못된 'path' 매개변수",
		"backend.git.invalid_ref": "잘못된 'ref' 매개변수",
		"backend.search.not_ready": "검색 인덱스가 준비되지 않았습니다",
		"backend.search.query_required": "필수 매개변수가 없습니다: q",
		"backend.search.invalid_from": "잘못된 'from' 매개변수입니다. 'user', 'assistant', 'title' 중 하나여야 합니다.",
		"backend.usage.range_number": "range_days는 숫자여야 합니다.",
		"backend.usage.range_bounds": "range_days는 0.25 이상 1825 이하여야 합니다.",
		"backend.usage.bucket_integer": "bucket_minutes는 정수여야 합니다.",
		"backend.usage.before_invalid": "잘못된 'before' 날짜/시간 형식입니다.",
		"backend.notifications.urls_required": "'urls'는 비어 있지 않은 문자열로 이루어진 비어 있지 않은 목록이어야 합니다",
		"backend.bookmarks.fields_required": "session_id, relative_path, name이 필요합니다",
		"backend.bookmarks.outside_directory": "경로가 아티팩트 디렉터리를 벗어납니다",
		"backend.bookmarks.file_not_found": "아티팩트 파일을 찾을 수 없습니다",
		"backend.bookmarks.name_empty": "name은 비울 수 없습니다",
		"backend.bookmarks.url_required": "url이 필요합니다",
		"backend.bookmarks.invalid_host_kind": "kind는 public/loopback/lan 중 하나여야 합니다",
		"backend.request.field_required": "'{field}' 필드가 없습니다",
		"backend.request.query_required": "'{parameter}' 쿼리 매개변수가 없습니다",
		"backend.request.boolean_required": "{field} 값은 boolean이어야 합니다",
		"backend.request.string_or_null": "{field} 값은 문자열 또는 null이어야 합니다",
		"backend.sessions.layout_object": "layout은 객체여야 합니다",
		"backend.sessions.goal_timestamp_required": "dismiss_goal은 목표의 created_at이어야 합니다",
		"backend.sessions.invalid_limit": "잘못된 'limit' 매개변수입니다. 1 이상 {maximum} 이하의 정수여야 합니다.",
		"backend.sessions.ids_required": "'ids'는 1개 이상 {maximum}개 이하의 세션 ID 목록이어야 합니다",
		"backend.search.invalid_match_mode": "잘못된 'match_mode' 매개변수입니다. {values} 중 하나여야 합니다.",
		"backend.usage.invalid_bucket": "bucket_minutes는 {values} 중 하나여야 합니다.",
		"backend.request.unknown_provider": "알 수 없는 공급자 {provider}입니다.",
		"backend.search.invalid_after": "잘못된 'after' 매개변수입니다. {value} 값은 유효한 ISO 날짜/시간이 아닙니다.",
		"backend.search.invalid_before": "잘못된 'before' 매개변수입니다. {value} 값은 유효한 ISO 날짜/시간이 아닙니다.",
		"backend.search.failed": "검색 실패: {detail}",
		"backend.request.unknown_provider_colon": "알 수 없는 공급자: {provider}.",
		"backend.sessions.invalid_pin": "pinned는 null 또는 {values} 중 하나여야 합니다",
		"backend.projects.directory_create_failed": "디렉터리를 만들지 못했습니다: {detail}",
		"backend.directory.open_none": "이 세션에는 열 디렉터리가 없습니다",
		"backend.directory.open_not_local": "폴더는 TwiCC를 실행하는 컴퓨터에서만 열 수 있습니다",
		"backend.directory.open_missing": "디렉터리가 존재하지 않습니다(더 이상 없음)",
		"backend.directory.open_no_opener": "TwiCC를 실행하는 컴퓨터에서 파일 탐색기를 여는 프로그램을 사용할 수 없습니다",
		"backend.directory.open_failed": "파일 탐색기를 열지 못했습니다",
		"backend.sessions.not_found": "세션을 찾을 수 없습니다",
		"android.instances.subtitle": "HTTPS 터널을 통해 기존 TwiCC 서버에 연결합니다.",
		"android.instances.saved": "저장된 인스턴스",
		"android.instances.lastUsed": "마지막 사용",
		"android.instances.emptyTitle": "아직 인스턴스가 없습니다",
		"android.instances.emptyBody": "시작하려면 TwiCC 서버 주소를 추가하십시오.",
		"android.instances.add": "인스턴스 추가",
		"android.instances.editTitle": "인스턴스 편집",
		"android.instances.nameLabel": "이름(선택)",
		"android.instances.addressLabel": "서버 주소",
		"android.instances.addressHint": "HTTPS만 지원합니다. 새 주소는 새 로그인으로 시작합니다.",
		"android.instances.remove": "제거",
		"android.instances.removeTitle": "{name} 제거하시겠습니까?",
		"android.instances.removeMessage": "이 주소를 제거하고 각 엔진에서 해당 로그인과 Web 저장소의 삭제를 요청합니다. 서버는 변경되지 않습니다.",
		"android.instances.openDescription": "{name}, {address} 열기",
		"android.instances.editDescription": "{name} 편집",
		"android.instances.removeDescription": "{name} 제거",
		"android.instances.errors.duplicate": "이 서버 주소는 이미 저장되어 있습니다.",
		"android.instances.errors.invalidAddress": "유효한 HTTPS 주소를 입력하십시오.",
		"android.instances.errors.httpsRequired": "https://twicc.example.com 같은 HTTPS 주소를 사용하십시오.",
		"android.instances.errors.originRequired": "자격 증명, 쿼리, 프래그먼트가 없는 서버 주소를 사용하십시오.",
		"android.instances.errors.rootRequired": "페이지 경로가 없는 서버 루트 주소를 사용하십시오.",
		"android.instances.errors.invalidPort": "유효한 포트 번호를 입력하십시오.",
		"android.browser.menuDescription": "{name}의 Android 앱 메뉴",
		"android.browser.version": "TwiCC {version} · {engine}",
		"android.browser.errors.engineStart": "{engine} 시작에 실패했습니다. 엔진 설치를 확인한 후 TwiCC를 다시 여십시오.",
		"android.browser.errors.rendererStopped": "페이지가 예기치 않게 중지되었습니다. 다시 시도하여 TwiCC를 다시 여십시오.",
		"android.browser.errors.instanceRemoved": "이 인스턴스는 더 이상 저장되어 있지 않습니다.",
		"android.browser.errors.sessionClosed": "브라우저 세션이 닫혔습니다.",
		"android.browser.errors.unreachable": "{name}에 연결할 수 없습니다. 연결과 HTTPS 터널을 확인한 후 다시 시도하십시오.",
		"android.browser.errors.certificate": "HTTPS 인증서를 확인할 수 없습니다. 터널 인증서와 휴대폰 날짜를 확인하십시오.",
		"android.browser.errors.httpStatus": "서버가 HTTP {status} 응답을 반환했습니다. 터널 또는 서버를 확인한 뒤 다시 시도하십시오.",
		"android.browser.errors.pageBlocked": "이 페이지는 TwiCC 안에서 열 수 없습니다. 서버로 돌아가려면 다시 시도하십시오.",
		"android.browser.errors.webviewProfiles": "별도 인스턴스를 사용하려면 Android System WebView 또는 Chrome을 업데이트하십시오.",
		"android.browser.errors.linkUnsupported": "지원하지 않는 링크 유형입니다.",
		"android.browser.errors.browserUnavailable": "이 링크를 열 수 있는 브라우저가 없습니다.",
		"android.browser.errors.applicationUnavailable": "이 링크를 열 수 있는 앱이 없습니다.",
		"android.files.errors.pickerUnavailable": "사용할 수 있는 파일 선택기가 없습니다.",
		"android.files.errors.folderUnsupported": "폴더 업로드는 지원하지 않습니다. 대신 개별 파일을 선택하십시오.",
		"android.files.errors.readFailed": "선택한 파일을 읽을 수 없습니다. 다시 시도하십시오.",
		"android.downloads.browserRequired": "이 다운로드에는 브라우저가 필요합니다. blob 또는 data 내보내기를 저장하려면 브라우저에서 페이지를 여십시오.",
		"android.downloads.started": "다운로드를 시작했습니다. Android 다운로드 알림을 확인하십시오.",
		"android.downloads.saving": "{filename} 파일을 다운로드 폴더에 저장하는 중…",
		"android.downloads.saved": "{filename} 파일을 다운로드 폴더에 저장했습니다.",
		"android.downloads.errors.startFailed": "다운로드를 시작할 수 없습니다. 브라우저에서 이 페이지를 열어 보십시오.",
		"android.downloads.errors.saveUnavailable": "이 다운로드를 저장할 수 없습니다. 브라우저에서 페이지를 열어 보십시오.",
		"android.downloads.errors.failed": "다운로드에 실패했습니다. 연결을 확인하고 다시 시도하십시오.",
		"android.speech.channel": "타임라인 음성",
		"android.speech.notificationTitle": "{name} · 음성",
		"android.speech.preparing": "준비 중",
		"android.speech.reading": "읽는 중",
		"android.speech.waiting": "대기 중",
		"android.speech.reconnecting": "다시 연결 중",
		"android.speech.recoveryAnnouncement": "연결이 복구되었습니다. 중단된 동안 받은 메시지는 읽지 않습니다. 자동 읽기를 다시 시작합니다.",
		"android.speech.stopping": "정지 중",
		"android.speech.skip": "건너뛰기",
		"android.speech.stopAll": "정지",
		"android.speech.pauseTimeline": "일시정지",
		"android.speech.resumeTimeline": "재개",
		"android.speech.timelinePaused": "타임라인 읽기를 일시정지했습니다",
		"android.speech.notificationsRequired": "백그라운드 건너뛰기와 모두 정지 제어를 사용하려면 음성 알림을 활성화하십시오. 그런 다음 음성을 다시 시작하십시오.",
		"android.speech.batteryTitle": "타임라인 듣기와 배터리",
		"android.speech.batteryAdvice": "배터리 설정을 바꾸지 않고도 타임라인 듣기를 사용할 수 있습니다. Android는 백그라운드에서 또는 화면이 꺼진 상태에서 음성을 지연시키거나 중단할 수 있습니다. TwiCC의 배터리 사용을 제한 없이 허용하면 백그라운드 듣기가 개선됩니다. 이 설정은 나중에 Android 설정 → 앱 → TwiCC → 배터리에서 변경할 수 있습니다.\n\n변경 없이 계속하여 지금 시작하거나, 설정을 연 뒤 듣기를 다시 활성화하십시오.",
		"android.speech.continueWithoutChanges": "변경 없이 계속",
		"android.speech.settingsTitle": "음성 설정 필요",
		"android.speech.openSettings": "설정 열기",
		"android.instances.title": "TwiCC",
		"android.speech.errors.updateRequired": "음성을 사용할 수 없습니다. Android 앱을 업데이트하고 다시 시도하십시오.",
		"android.speech.errors.staleDocument": "이 페이지를 다시 로드한 뒤 음성을 다시 시도하십시오.",
		"android.speech.errors.playbackChanged": "음성 재생 상태가 변경되었습니다. 다시 시도하십시오.",
		"android.speech.errors.changeFailed": "음성 재생을 변경할 수 없습니다. 페이지를 다시 로드하고 다시 시도하십시오.",
		"android.speech.errors.instanceRequired": "음성을 시작하기 전에 저장된 인스턴스를 여십시오.",
		"android.speech.errors.credentialsUnavailable": "이 인스턴스를 다시 연 뒤 음성을 다시 시작하십시오.",
		"android.speech.errors.stopping": "음성을 정지하는 중입니다. 잠시 기다린 뒤 다시 시도하십시오.",
		"android.speech.errors.staleSession": "이 알림은 이전 음성 세션에 속합니다.",
		"android.speech.errors.instanceChanged": "활성 인스턴스가 변경되었습니다.",
		"android.speech.errors.androidStopped": "Android가 음성을 정지했습니다. 음성을 다시 시작하십시오.",
		"android.speech.errors.instanceClosed": "활성 인스턴스가 닫혔습니다. 계속하려면 음성을 다시 시작하십시오.",
		"android.speech.errors.visibleRequired": "음성을 시작하기 전에 TwiCC를 여십시오.",
		"android.speech.errors.batteryChoiceRequired": "배터리 안내 대화상자에서 계속할 방법을 선택하십시오.",
		"android.speech.errors.generationFailed": "음성 생성에 실패했습니다",
		"android.speech.errors.interrupted": "오디오 재생이 중단되었습니다.",
		"android.speech.errors.playbackFailed": "오디오 재생을 시작할 수 없습니다.",
		"android.speech.errors.retryPlayback": "TwiCC에 연결할 수 없습니다. 재생을 다시 시작하십시오.",
		"android.speech.errors.failed": "음성 실패",
		"android.speech.errors.audioRequest": "TTS 요청에 실패했습니다 ({status})",
		"android.speech.errors.audioEmpty": "TTS 오디오가 비어 있습니다",
		"android.speech.errors.audioFormat": "지원하지 않는 음성 오디오 형식",
		"android.speech.errors.audioStorage": "이 기기에 음성 오디오를 저장할 수 없습니다",
		"android.push.soundTitle": "TwiCC — {sound}",
		"android.push.channels.finished": "작업 완료",
		"android.push.channels.attention": "질문 및 승인",
		"android.push.channels.peer": "피어 메시지 및 요청",
		"android.push.distributorLabel": "TwiCC 알림",
		"android.push.titleWithInstance": "{title} · {instance}",
		"android.push.genericTitle": "TwiCC 알림",
		"android.push.genericBody": "이 알림을 보려면 TwiCC를 여십시오.",
		"android.push.errors.updateApp": "Android 알림을 사용할 수 없습니다. Android 앱을 업데이트하고 다시 시도하십시오.",
		"android.push.errors.updateServer": "상세 Android 알림을 사용하려면 이 TwiCC 서버를 업데이트하십시오. 그때까지는 알림에 일반 메시지가 표시됩니다.",
		"android.push.finishedWithShells": "{finished} — {shells}",
		"android.push.extraUsageBody": "{sentence}\n{usage}",
		"android.push.peerBody": "\"{title}\"\n{preview}",
		"android.push.peerBodyWithProject": "{message}\n프로젝트: {project}",
		"android.push.peerBodyWithSession": "{message}\n세션: {session}",
		"android.push.peerRequestBody": "{peer}에서 내 인스턴스와 페어링을 요청했습니다.\n주소: {address}",
		"android.push.projectWithParent": "{parent} › {project}",
		"android.language.errors.unsupported": "이 언어는 Android 앱에서 사용할 수 없습니다. 앱을 업데이트하고 다시 시도하십시오.",
		"android.language.errors.changed": "앱 언어가 변경되었습니다. 언어를 다시 선택하십시오.",
		"android.language.errors.invalidRevision": "앱 언어 요청이 올바르지 않습니다. 이 페이지를 다시 로드하고 다시 시도하십시오.",
		"android.language.errors.revisionExhausted": "앱 언어를 변경할 수 없습니다.",
		"android.language.errors.saveFailed": "앱 언어를 저장할 수 없습니다. 다시 시도하십시오.",
		"android.language.errors.staleDocument": "앱 언어를 변경하기 전에 이 페이지를 다시 로드하십시오.",
		"android.language.errors.updateApp": "인터페이스 언어를 동기화하려면 Android 앱을 업데이트하십시오.",
		"android.language.errors.updateServer": "인터페이스 언어를 동기화하려면 이 TwiCC 서버를 업데이트하십시오.",
		"android.share.chooserTitle": "어느 TwiCC로 공유하시겠습니까?",
		"android.share.nothingToShare": "공유할 항목이 없습니다.",
		"android.share.addInstanceFirst": "먼저 TwiCC 인스턴스를 추가하십시오.",
		"android.share.cancelled": "공유를 취소했습니다.",
		"android.share.filesRejected": "{count}개 파일을 공유할 수 없습니다.",
		"android.share.textFailed": "텍스트를 공유할 수 없습니다.",
		"android.share.interrupted": "공유가 중단되었습니다. 다시 공유하십시오.",
		"android.share.updateServer": "파일을 공유하려면 TwiCC 서버를 업데이트하십시오.",
		"android.share.shareAgain": "다시 공유하십시오.",
		"android.share.errors.updateApp": "파일을 공유하려면 TwiCC 앱을 업데이트하십시오.",
		"android.share.errors.unknownShare": "이 공유는 더 이상 사용할 수 없습니다.",
		"android.shareDialog.title": "세션에 공유",
		"android.shareDialog.textNote": "텍스트가 메시지에 추가됩니다.",
		"android.shareDialog.existingSession": "기존 세션",
		"android.shareDialog.newSession": "새 세션",
		"android.shareDialog.attach": "첨부",
		"android.shareDialog.preparing": "파일 준비 중…",
		"android.shareDialog.unnamedFile": "이름 없는 파일",
		"android.shareDialog.errors.noFiles": "공유한 파일이 도착하지 않았습니다. 다시 시도하십시오.",
		"android.shareDialog.errors.attachFailed": "공유를 첨부할 수 없습니다. 추가된 항목이 없습니다. 다시 시도하십시오.",
		"android.shareDialog.errors.noProvider": "활성 공급자가 없습니다. 계속하려면 공급자를 활성화하십시오.",
		"android.shareDialog.errors.previousShareFailed": "이전 공유를 추가할 수 없습니다. 다시 공유하십시오.",
		"android.speech.errors.cookieSupport": "네이티브 음성에는 GET_COOKIE_INFO를 지원하는 WebView가 필요합니다. Android System WebView를 업데이트하십시오."
	};
})), vg = /* @__PURE__ */ c({ default: () => gg }), yg = o((() => {
	_g();
})), bg = /* @__PURE__ */ s(((e, t) => {
	(function(n, r) {
		typeof e == "object" && t !== void 0 ? t.exports = r(Ch()) : typeof define == "function" && define.amd ? define(["dayjs"], r) : (n = typeof globalThis < "u" ? globalThis : n || self).dayjs_locale_ko = r(n.dayjs);
	})(e, (function(e) {
		function t(e) {
			return e && typeof e == "object" && "default" in e ? e : { default: e };
		}
		var n = t(e), r = {
			name: "ko",
			weekdays: "일요일_월요일_화요일_수요일_목요일_금요일_토요일".split("_"),
			weekdaysShort: "일_월_화_수_목_금_토".split("_"),
			weekdaysMin: "일_월_화_수_목_금_토".split("_"),
			months: "1월_2월_3월_4월_5월_6월_7월_8월_9월_10월_11월_12월".split("_"),
			monthsShort: "1월_2월_3월_4월_5월_6월_7월_8월_9월_10월_11월_12월".split("_"),
			ordinal: function(e) {
				return e + "일";
			},
			formats: {
				LT: "A h:mm",
				LTS: "A h:mm:ss",
				L: "YYYY.MM.DD.",
				LL: "YYYY년 MMMM D일",
				LLL: "YYYY년 MMMM D일 A h:mm",
				LLLL: "YYYY년 MMMM D일 dddd A h:mm",
				l: "YYYY.MM.DD.",
				ll: "YYYY년 MMMM D일",
				lll: "YYYY년 MMMM D일 A h:mm",
				llll: "YYYY년 MMMM D일 dddd A h:mm"
			},
			meridiem: function(e) {
				return e < 12 ? "오전" : "오후";
			},
			relativeTime: {
				future: "%s 후",
				past: "%s 전",
				s: "몇 초",
				m: "1분",
				mm: "%d분",
				h: "한 시간",
				hh: "%d시간",
				d: "하루",
				dd: "%d일",
				M: "한 달",
				MM: "%d달",
				y: "일 년",
				yy: "%d년"
			}
		};
		return n.default.locale(r, null, !0), r;
	}));
})), xg = Object.freeze([
	{
		value: "en",
		label: "English"
	},
	{
		value: "de",
		label: "Deutsch"
	},
	{
		value: "es",
		label: "Español"
	},
	{
		value: "fr",
		label: "Français"
	},
	{
		value: "pt-BR",
		label: "Português (Brasil)"
	},
	{
		value: "ko",
		label: "한국어"
	}
]);
function Sg(e) {
	return xg.some((t) => t.value === e);
}
function Cg(e) {
	try {
		e ?? (e = globalThis.localStorage);
		let t = JSON.parse(e?.getItem("twicc-settings") || "{}")?.locale;
		return Sg(t) ? t : "en";
	} catch {
		return "en";
	}
}
var wg = {
	de: async () => {
		let [e] = await Promise.all([
			Promise.resolve().then(() => (Sh(), xh)),
			Promise.resolve().then(() => /* @__PURE__ */ u(wh(), 1)),
			typeof window > "u" ? null : Promise.resolve().then(() => (Hh(), Vh))
		]);
		return e.default;
	},
	es: async () => {
		let [e] = await Promise.all([
			Promise.resolve().then(() => (Kh(), Gh)),
			Promise.resolve().then(() => /* @__PURE__ */ u(qh(), 1)),
			typeof window > "u" ? null : Promise.resolve().then(() => (Zh(), Jh))
		]);
		return e.default;
	},
	fr: async () => {
		let [e] = await Promise.all([
			Promise.resolve().then(() => (tg(), eg)),
			Promise.resolve().then(() => /* @__PURE__ */ u(ng(), 1)),
			typeof window > "u" ? null : Promise.resolve().then(() => (og(), rg))
		]);
		return e.default;
	},
	"pt-BR": async () => {
		let [e] = await Promise.all([
			Promise.resolve().then(() => (ug(), lg)),
			Promise.resolve().then(() => /* @__PURE__ */ u(dg(), 1)),
			typeof window > "u" ? null : Promise.resolve().then(() => (hg(), fg))
		]);
		return e.default;
	},
	ko: async () => {
		let [e] = await Promise.all([Promise.resolve().then(() => (yg(), vg)), Promise.resolve().then(() => /* @__PURE__ */ u(bg(), 1))]);
		return e.default;
	}
}, Tg = { fr: (e, t) => t === 2 ? Math.abs(e) < 2 ? 0 : 1 : e ? Math.abs(e) === 1 ? 1 : 2 : 0 };
function Eg(e = wg) {
	let t = /* @__PURE__ */ new Map([["en", vh]]), n = /* @__PURE__ */ new Map(), r = 0;
	function i(e = "en") {
		return ph({
			legacy: !1,
			globalInjection: !0,
			locale: Sg(e) ? e : "en",
			fallbackLocale: "en",
			pluralRules: Tg,
			messages: Object.fromEntries([...t].map(([e, t]) => [e, { ...t }]))
		});
	}
	let a = i();
	async function o(r) {
		if (!a.global.availableLocales.includes(r)) {
			if (!Sg(r) || !Object.hasOwn(e, r)) throw Error(`No catalog loader for locale: ${r}`);
			if (!n.has(r)) {
				let i = Promise.resolve().then(() => e[r]()).then((e) => {
					t.set(r, e), a.global.setLocaleMessage(r, { ...e });
				}).finally(() => n.delete(r));
				n.set(r, i);
			}
			await n.get(r);
		}
	}
	function s(e, t) {
		a.global.locale.value = e, t && (t.documentElement.lang = e, t.documentElement.style?.setProperty("--twicc-loading-label", JSON.stringify(a.global.t("common.status.loading"))));
	}
	async function c(e, t = globalThis.document) {
		let n = ++r, i = Sg(e) ? e : "en";
		if (!a.global.availableLocales.includes(i)) try {
			await o(i);
		} catch (e) {
			if (n !== r) return;
			console.warn(`Could not load locale ${i}; using English.`, e), i = "en";
		}
		if (n === r) return s(i, t), i;
	}
	return {
		createAppI18n: i,
		i18n: a,
		loadLocaleMessages: o,
		setLocale: c
	};
}
var { createAppI18n: Dg, i18n: Og, loadLocaleMessages: kg, setLocale: Ag } = Eg(), jg = {
	format: 1,
	locales: [
		"en",
		"de",
		"es",
		"fr",
		"pt-BR"
	],
	messages: /* @__PURE__ */ JSON.parse("{\"android.instances.subtitle\":{},\"android.instances.saved\":{},\"android.instances.lastUsed\":{},\"android.instances.emptyTitle\":{},\"android.instances.emptyBody\":{},\"android.instances.add\":{},\"android.instances.editTitle\":{},\"android.instances.nameLabel\":{},\"android.instances.addressLabel\":{},\"android.instances.addressHint\":{},\"android.instances.remove\":{},\"android.instances.removeTitle\":{},\"android.instances.removeMessage\":{},\"android.instances.openDescription\":{},\"android.instances.editDescription\":{},\"android.instances.removeDescription\":{},\"android.instances.errors.duplicate\":{},\"android.instances.errors.invalidAddress\":{},\"android.instances.errors.httpsRequired\":{},\"android.instances.errors.originRequired\":{},\"android.instances.errors.rootRequired\":{},\"android.instances.errors.invalidPort\":{},\"android.browser.menuDescription\":{},\"android.browser.version\":{},\"android.browser.errors.engineStart\":{},\"android.browser.errors.rendererStopped\":{},\"android.browser.errors.instanceRemoved\":{},\"android.browser.errors.sessionClosed\":{},\"android.browser.errors.unreachable\":{},\"android.browser.errors.certificate\":{},\"android.browser.errors.httpStatus\":{},\"android.browser.errors.pageBlocked\":{},\"android.browser.errors.webviewProfiles\":{},\"android.browser.errors.linkUnsupported\":{},\"android.browser.errors.browserUnavailable\":{},\"android.browser.errors.applicationUnavailable\":{},\"android.files.errors.pickerUnavailable\":{},\"android.files.errors.folderUnsupported\":{},\"android.files.errors.readFailed\":{},\"android.downloads.browserRequired\":{},\"android.downloads.started\":{},\"android.downloads.saving\":{},\"android.downloads.saved\":{},\"android.downloads.errors.startFailed\":{},\"android.downloads.errors.saveUnavailable\":{},\"android.downloads.errors.failed\":{},\"android.speech.channel\":{},\"android.speech.notificationTitle\":{},\"android.speech.preparing\":{},\"android.speech.reading\":{},\"android.speech.waiting\":{},\"android.speech.reconnecting\":{},\"android.speech.recoveryAnnouncement\":{},\"android.speech.stopping\":{},\"android.speech.skip\":{},\"android.speech.stopAll\":{},\"android.speech.pauseTimeline\":{},\"android.speech.resumeTimeline\":{},\"android.speech.timelinePaused\":{},\"android.speech.notificationsRequired\":{},\"android.speech.batteryTitle\":{},\"android.speech.batteryAdvice\":{},\"android.speech.continueWithoutChanges\":{},\"android.speech.settingsTitle\":{},\"android.speech.openSettings\":{},\"common.actions.ok\":{},\"android.speech.errors.cookieSupport\":{},\"android.instances.title\":{},\"android.speech.errors.updateRequired\":{},\"android.speech.errors.staleDocument\":{},\"android.speech.errors.playbackChanged\":{},\"android.speech.errors.changeFailed\":{},\"android.speech.errors.instanceRequired\":{},\"android.speech.errors.credentialsUnavailable\":{},\"android.speech.errors.stopping\":{},\"android.speech.errors.staleSession\":{},\"android.speech.errors.instanceChanged\":{},\"android.speech.errors.androidStopped\":{},\"android.speech.errors.instanceClosed\":{},\"android.speech.errors.visibleRequired\":{},\"android.speech.errors.batteryChoiceRequired\":{},\"android.speech.errors.generationFailed\":{},\"android.speech.errors.interrupted\":{},\"android.speech.errors.playbackFailed\":{},\"android.speech.errors.retryPlayback\":{},\"android.speech.errors.failed\":{},\"android.speech.errors.audioRequest\":{},\"android.speech.errors.audioEmpty\":{},\"android.speech.errors.audioFormat\":{},\"android.speech.errors.audioStorage\":{},\"android.push.soundTitle\":{},\"settings.notifications.sounds.beep\":{},\"settings.notifications.sounds.chime\":{},\"settings.notifications.sounds.ping\":{},\"settings.notifications.sounds.pop\":{},\"settings.notifications.sounds.bloop\":{},\"settings.notifications.sounds.tink\":{},\"settings.notifications.sounds.knock\":{},\"settings.notifications.sounds.sweep\":{},\"settings.notifications.sounds.signal\":{},\"settings.notifications.sounds.ripple\":{},\"android.push.channels.finished\":{},\"android.push.channels.attention\":{},\"android.push.channels.peer\":{},\"android.push.distributorLabel\":{},\"android.push.titleWithInstance\":{},\"android.push.genericTitle\":{},\"android.push.genericBody\":{},\"android.push.errors.updateApp\":{},\"android.push.errors.updateServer\":{},\"android.push.finishedWithShells\":{},\"android.push.extraUsageBody\":{},\"android.push.peerBody\":{},\"android.push.peerBodyWithProject\":{},\"android.push.peerBodyWithSession\":{},\"android.push.peerRequestBody\":{},\"android.language.errors.unsupported\":{},\"android.language.errors.changed\":{},\"android.language.errors.invalidRevision\":{},\"android.language.errors.revisionExhausted\":{},\"android.language.errors.saveFailed\":{},\"android.language.errors.staleDocument\":{},\"android.language.errors.updateApp\":{},\"android.language.errors.updateServer\":{},\"android.share.chooserTitle\":{},\"android.share.nothingToShare\":{},\"android.share.addInstanceFirst\":{},\"android.share.cancelled\":{},\"android.share.filesRejected\":{\"numberFormats\":{\"count\":\"decimal\"}},\"android.share.textFailed\":{},\"android.share.interrupted\":{},\"android.share.updateServer\":{},\"android.share.shareAgain\":{},\"android.share.errors.updateApp\":{},\"android.share.errors.unknownShare\":{},\"common.actions.save\":{},\"common.actions.cancel\":{},\"common.actions.retry\":{},\"composer.status.startingProvider\":{},\"common.sessionCount\":{\"numberFormats\":{\"count\":\"decimal\"}},\"workspace.projectCount\":{\"numberFormats\":{\"count\":\"decimal\"}},\"common.android.errors.actionFailed\":{},\"common.android.errors.closed\":{},\"common.android.errors.invalidNotification\":{},\"common.android.errors.speechPreparing\":{},\"common.android.errors.tooLarge\":{},\"common.android.errors.unreachable\":{},\"navigation.android.active\":{},\"navigation.android.browser\":{},\"navigation.android.copyUrl\":{},\"navigation.android.forceRefresh\":{},\"navigation.android.manage\":{},\"navigation.android.menu\":{},\"navigation.android.refresh\":{},\"navigation.android.refreshHint\":{},\"navigation.android.refreshQuestion\":{},\"navigation.android.reload\":{},\"navigation.android.serverHome\":{},\"navigation.android.unsupportedState\":{},\"navigation.android.urlCopied\":{},\"session.notifications.activityTimeout\":{},\"session.notifications.agentStoppedBeforeAck\":{},\"session.notifications.approval\":{},\"session.notifications.attention\":{},\"session.notifications.body\":{},\"session.notifications.creditsRemaining\":{\"numberFormats\":{\"count\":\"decimal\"}},\"session.notifications.creditsUsed\":{\"numberFormats\":{\"used\":\"decimal\"}},\"session.notifications.creditsUsedOf\":{\"numberFormats\":{\"used\":\"decimal\",\"limit\":\"decimal\"}},\"session.notifications.enabledLabel\":{},\"session.notifications.errors.update\":{},\"session.notifications.extraUsageSentence\":{},\"session.notifications.extraUsageTitle\":{},\"session.notifications.finished\":{},\"session.notifications.instance\":{},\"session.notifications.invalidTitle\":{},\"session.notifications.invalidTitleDetail\":{},\"session.notifications.invalidTitleUnknown\":{},\"session.notifications.moneyUsed\":{\"numberFormats\":{\"used\":\"decimal\"}},\"session.notifications.moneyUsedOf\":{\"numberFormats\":{\"used\":\"decimal\",\"limit\":\"decimal\"}},\"session.notifications.mute\":{},\"session.notifications.mutedLabel\":{},\"session.notifications.muteTooltip\":{},\"session.notifications.notConnected\":{},\"session.notifications.peerAccepted\":{},\"session.notifications.peerDelivered\":{},\"session.notifications.peerDone\":{},\"session.notifications.peerMessage\":{},\"session.notifications.peerRefused\":{},\"session.notifications.peerReply\":{},\"session.notifications.peerRequest\":{},\"session.notifications.peerRequestFrom\":{},\"session.notifications.peerVerification\":{},\"session.notifications.providerDisabled\":{},\"session.notifications.question\":{},\"session.notifications.settingsInvalid\":{},\"session.notifications.shells\":{\"numberFormats\":{\"count\":\"decimal\"}},\"session.notifications.startTimeout\":{},\"session.notifications.terminated\":{},\"session.notifications.turnFinished\":{},\"session.notifications.unknownError\":{},\"session.notifications.unmuteTooltip\":{},\"session.notifications.updateAvailable\":{},\"session.notifications.viewChanges\":{},\"session.speech.errors.cut\":{},\"session.speech.errors.gone\":{},\"session.speech.errors.identityRequired\":{},\"session.speech.errors.initializing\":{},\"session.speech.errors.nativeUnavailable\":{},\"session.speech.errors.noConfig\":{},\"session.speech.errors.refused\":{},\"session.speech.errors.requestFailed\":{},\"session.speech.errors.startFailed\":{},\"session.speech.errors.summaryGone\":{},\"session.speech.errors.unavailable\":{},\"session.speech.errors.unreachable\":{},\"backend.tts.audioGone\":{},\"backend.tts.audioCut\":{},\"backend.tts.textTooLong\":{},\"backend.tts.speedNumber\":{},\"backend.tts.textRequired\":{},\"backend.tts.modelRequired\":{},\"backend.tts.summaryReference\":{},\"backend.tts.summarySavedId\":{},\"backend.tts.summaryFingerprint\":{},\"backend.tts.summaryHashRequiresSaved\":{},\"backend.tts.summaryHandle\":{},\"backend.tts.scriptId\":{},\"backend.tts.configMatches\":{},\"backend.tts.summarySavedGone\":{},\"backend.tts.summaryChanged\":{},\"backend.tts.summaryGone\":{},\"backend.tts.failed\":{},\"backend.tts.nothingToRead\":{},\"backend.tts.configNotSaved\":{},\"backend.tts.configNotValidated\":{},\"backend.tts.scriptMissing\":{},\"backend.tts.pcmRateRequired\":{},\"backend.tts.commandMissing\":{},\"backend.tts.openrouterTimeout\":{},\"backend.tts.openrouterUnreachable\":{},\"backend.tts.summaryStopped\":{},\"backend.tts.stopped\":{},\"backend.tts.partFormatChanged\":{},\"backend.tts.fieldString\":{},\"backend.tts.originChoices\":{},\"backend.tts.formatChoices\":{},\"backend.tts.apiKeyRequired\":{},\"backend.tts.scriptStart\":{},\"backend.tts.scriptStalled\":{},\"backend.tts.scriptAudioLarge\":{},\"backend.tts.scriptOutputPath\":{},\"backend.tts.scriptPathReused\":{},\"backend.tts.scriptUnreadable\":{},\"backend.tts.scriptExit\":{},\"backend.tts.scriptSignal\":{},\"backend.tts.audioExpired\":{},\"backend.tts.authenticationExpired\":{},\"backend.tts.sessionLost\":{},\"backend.tts.invalidCommand\":{},\"backend.tts.scopeUnavailable\":{},\"backend.tts.catchupIncomplete\":{},\"backend.tts.configurationUnavailable\":{},\"backend.tts.notMp3\":{},\"backend.tts.notWav\":{},\"backend.tts.wav16bit\":{},\"backend.tts.wavFormat\":{},\"backend.tts.noAudio\":{},\"backend.tts.chooseMp3\":{},\"backend.tts.chooseWav\":{},\"backend.tts.oggUnsupported\":{},\"backend.tts.flacUnsupported\":{},\"backend.tts.mp4Unsupported\":{},\"backend.tts.openrouterStatus\":{},\"backend.tts.provider400Hint\":{},\"backend.tts.adaptationStopped\":{},\"settings.notifications.targets.extraUsage\":{},\"settings.general.language.label\":{},\"peer.toast.unnamedInstance\":{},\"common.labels.unknown\":{},\"android.push.projectWithParent\":{},\"project.projectless.sessions\":{}}"),
	bootstrapResources: {
		tts_channel: { key: "android.speech.channel" },
		tts_notification_title: {
			key: "android.speech.notificationTitle",
			parameters: { name: "%1$s" }
		},
		tts_preparing: { key: "android.speech.preparing" },
		tts_reading: { key: "android.speech.reading" },
		tts_waiting: { key: "android.speech.waiting" },
		tts_reconnecting: { key: "android.speech.reconnecting" },
		tts_stopping: { key: "android.speech.stopping" },
		tts_skip: { key: "android.speech.skip" },
		tts_stop_all: { key: "android.speech.stopAll" },
		tts_pause_timeline: { key: "android.speech.pauseTimeline" },
		tts_resume_timeline: { key: "android.speech.resumeTimeline" },
		tts_timeline_paused: { key: "android.speech.timelinePaused" },
		tts_notifications_required: { key: "android.speech.notificationsRequired" },
		tts_battery_title: { key: "android.speech.batteryTitle" },
		tts_battery_advice: { key: "android.speech.batteryAdvice" },
		tts_continue_without_changes: { key: "android.speech.continueWithoutChanges" },
		tts_settings_title: { key: "android.speech.settingsTitle" },
		tts_open_settings: { key: "android.speech.openSettings" },
		instances_title: { key: "android.instances.title" },
		instances_subtitle: { key: "android.instances.subtitle" },
		instances_saved: { key: "android.instances.saved" },
		instances_last_used: { key: "android.instances.lastUsed" },
		instances_empty_title: { key: "android.instances.emptyTitle" },
		instances_empty_body: { key: "android.instances.emptyBody" },
		instances_add: { key: "android.instances.add" },
		instances_edit_title: { key: "android.instances.editTitle" },
		instances_name_label: { key: "android.instances.nameLabel" },
		instances_address_label: { key: "android.instances.addressLabel" },
		instances_address_hint: { key: "android.instances.addressHint" },
		instances_save: { key: "common.actions.save" },
		instances_cancel: { key: "common.actions.cancel" },
		instances_remove: { key: "android.instances.remove" },
		instances_remove_title: {
			key: "android.instances.removeTitle",
			parameters: { name: "%1$s" }
		},
		instances_remove_message: { key: "android.instances.removeMessage" },
		instances_open_description: {
			key: "android.instances.openDescription",
			parameters: {
				name: "%1$s",
				address: "%2$s"
			}
		},
		instances_edit_description: {
			key: "android.instances.editDescription",
			parameters: { name: "%1$s" }
		},
		instances_remove_description: {
			key: "android.instances.removeDescription",
			parameters: { name: "%1$s" }
		}
	},
	nativeSources: /* @__PURE__ */ JSON.parse("{\"android/app/src/main/res/values/strings.xml\":{\"Timeline speech\":\"android.speech.channel\",\"%1$s · Speech\":\"android.speech.notificationTitle\",\"Preparing\":\"android.speech.preparing\",\"Reading\":\"android.speech.reading\",\"Waiting\":\"android.speech.waiting\",\"Reconnecting\":\"android.speech.reconnecting\",\"Stopping\":\"android.speech.stopping\",\"Skip\":\"android.speech.skip\",\"Stop all\":\"android.speech.stopAll\",\"Pause timeline\":\"android.speech.pauseTimeline\",\"Resume timeline\":\"android.speech.resumeTimeline\",\"Timeline reading paused\":\"android.speech.timelinePaused\",\"Enable speech notifications to use background Skip and Stop all controls. Then start speech again.\":\"android.speech.notificationsRequired\",\"Timeline listening and battery\":\"android.speech.batteryTitle\",\"You can use timeline listening without changing battery settings. Android may delay or interrupt speech in the background or with the screen off. Allow unrestricted battery use for TwiCC to improve background listening. You can change this later in Android Settings → Apps → TwiCC → Battery.\\\\n\\\\nContinue without changes to start now, or open Settings and then enable listening again.\":\"android.speech.batteryAdvice\",\"Continue without changes\":\"android.speech.continueWithoutChanges\",\"Speech settings required\":\"android.speech.settingsTitle\",\"Open Settings\":\"android.speech.openSettings\",\"TwiCC\":\"android.instances.title\",\"Connect to your existing TwiCC server through an HTTPS tunnel.\":\"android.instances.subtitle\",\"Saved instances\":\"android.instances.saved\",\"Last used\":\"android.instances.lastUsed\",\"No instances yet\":\"android.instances.emptyTitle\",\"Add the address of your TwiCC server to get started.\":\"android.instances.emptyBody\",\"Add instance\":\"android.instances.add\",\"Edit instance\":\"android.instances.editTitle\",\"Name (optional)\":\"android.instances.nameLabel\",\"Server address\":\"android.instances.addressLabel\",\"HTTPS only. A new address starts with a fresh login.\":\"android.instances.addressHint\",\"Save\":\"common.actions.save\",\"Cancel\":\"common.actions.cancel\",\"Remove\":\"android.instances.remove\",\"Remove %1$s?\":\"android.instances.removeTitle\",\"Remove this address and request deletion of its login and Web storage in each engine. The server is unchanged.\":\"android.instances.removeMessage\",\"Open %1$s, %2$s\":\"android.instances.openDescription\",\"Edit %1$s\":\"android.instances.editDescription\",\"Remove %1$s\":\"android.instances.removeDescription\"},\"android/app/src/main/java/com/twidi/twicc/AndroidAppBridge.kt\":{\"Could not complete this action. Reload this page and try again.\":\"common.android.errors.actionFailed\",\"Speech is unavailable. Update the Android app and try again.\":\"android.speech.errors.updateRequired\",\"Android notifications are unavailable. Update the Android app and try again.\":\"android.push.errors.updateApp\",\"This action contains too much data. Try a smaller selection.\":\"common.android.errors.tooLarge\"},\"android/app/src/main/java/com/twidi/twicc/BrowserActivity.kt\":{\"Android app menu for ${instance.name}\":\"android.browser.menuDescription\",\"${EngineProvider.engine.displayName} could not start. Check the engine installation, then reopen TwiCC.\":\"android.browser.errors.engineStart\",\"This link type is not supported.\":\"android.browser.errors.linkUnsupported\",\"The page stopped unexpectedly. Retry to reopen TwiCC.\":\"android.browser.errors.rendererStopped\",\"Manage instances\":\"navigation.android.manage\",\"TwiCC ${BuildConfig.VERSION_NAME} · ${EngineProvider.engine.displayName}\":\"android.browser.version\",\"Reload page\":\"navigation.android.reload\",\"Reload page (bypass cache)\":\"navigation.android.forceRefresh\",\"Force refresh?\":\"navigation.android.refreshQuestion\",\"Reload this page and bypass its resource cache. Your login and preferences stay saved. Unsaved text may be lost.\":\"navigation.android.refreshHint\",\"Server home\":\"navigation.android.serverHome\",\"Open in browser\":\"navigation.android.browser\",\"Copy current URL\":\"navigation.android.copyUrl\",\"URL copied\":\"navigation.android.urlCopied\",\"This instance is no longer saved.\":\"android.browser.errors.instanceRemoved\",\"The browser session is closed.\":\"android.browser.errors.sessionClosed\",\"Choose how to continue in the battery advice dialog.\":\"android.speech.errors.batteryChoiceRequired\",\"Speech is getting ready. Try again in a moment.\":\"common.android.errors.speechPreparing\",\"Retry\":\"common.actions.retry\",\"Cancel\":\"common.actions.cancel\",\"Refresh\":\"navigation.android.refresh\"},\"android/app/src/main/java/com/twidi/twicc/InstanceStore.kt\":{\"This server address is already saved.\":\"android.instances.errors.duplicate\"},\"android/app/src/main/java/com/twidi/twicc/MainActivity.kt\":{\"Enter a valid HTTPS address.\":\"android.instances.errors.invalidAddress\"},\"android/app/src/main/java/com/twidi/twicc/platform/BrowserDownloads.kt\":{\"This download needs a browser. Open the page in your browser to save blob or data exports.\":\"android.downloads.browserRequired\",\"Download started. Check Android's Downloads notification.\":\"android.downloads.started\",\"The download could not start. Try opening this page in your browser.\":\"android.downloads.errors.startFailed\",\"This download cannot be saved. Try opening the page in your browser.\":\"android.downloads.errors.saveUnavailable\",\"Saving $filename to Downloads…\":\"android.downloads.saving\",\"Saved $filename to Downloads.\":\"android.downloads.saved\",\"Download failed. Check your connection and try again.\":\"android.downloads.errors.failed\"},\"android/app/src/main/java/com/twidi/twicc/platform/ExternalLinks.kt\":{\"This link type is not supported.\":\"android.browser.errors.linkUnsupported\",\"Open in browser\":\"navigation.android.browser\",\"No browser is available to open this link.\":\"android.browser.errors.browserUnavailable\",\"No application can open this link.\":\"android.browser.errors.applicationUnavailable\"},\"android/app/src/main/java/com/twidi/twicc/platform/NativeRequests.kt\":{\"No file picker is available.\":\"android.files.errors.pickerUnavailable\",\"OK\":\"common.actions.ok\",\"Cancel\":\"common.actions.cancel\"},\"android/app/src/main/java/com/twidi/twicc/push/AndroidPush.kt\":{\"Finished work\":\"android.push.channels.finished\",\"Questions and approvals\":\"android.push.channels.attention\",\"Extra usage\":\"settings.notifications.targets.extraUsage\",\"Peer messages and requests\":\"android.push.channels.peer\",\"TwiCC notifications\":\"android.push.distributorLabel\"},\"android/app/src/main/java/com/twidi/twicc/push/AndroidPushService.kt\":{\"${payload.title} · ${saved.name}\":\"android.push.titleWithInstance\"},\"android/app/src/main/java/com/twidi/twicc/tts/NativeTtsBridge.kt\":{\"Speech is unavailable. Update the Android app and try again.\":\"android.speech.errors.updateRequired\",\"Speech is getting ready. Try again in a moment.\":\"common.android.errors.speechPreparing\",\"Reload this page, then try speech again.\":\"android.speech.errors.staleDocument\",\"Speech could not start. Reload the page and try again.\":\"session.speech.errors.startFailed\"},\"android/app/src/main/java/com/twidi/twicc/tts/PcmExtractor.kt\":{\"Unsupported speech audio format\":\"android.speech.errors.audioFormat\"},\"android/app/src/main/java/com/twidi/twicc/tts/TtsConnection.kt\":{\"Authentication expired. Open TwiCC and sign in again.\":\"backend.tts.authenticationExpired\",\"TTS request failed ($status)\":\"android.speech.errors.audioRequest\",\"TTS audio is empty\":\"android.speech.errors.audioEmpty\"},\"android/app/src/main/java/com/twidi/twicc/tts/TtsNotification.kt\":{\"Open TwiCC before starting speech.\":\"android.speech.errors.visibleRequired\"},\"android/app/src/main/java/com/twidi/twicc/tts/TtsPlayer.kt\":{\"Speech generation failed\":\"android.speech.errors.generationFailed\",\"The audio stopped before the end\":\"session.speech.errors.cut\",\"Audio playback was interrupted.\":\"android.speech.errors.interrupted\",\"Audio playback could not start.\":\"android.speech.errors.playbackFailed\",\"Could not reach TwiCC\":\"session.speech.errors.unreachable\",\"The audio is no longer available\":\"session.speech.errors.gone\",\"Could not reach TwiCC. Start playback again.\":\"android.speech.errors.retryPlayback\",\"Unsupported speech audio format\":\"android.speech.errors.audioFormat\",\"Could not store the speech audio on this device\":\"android.speech.errors.audioStorage\"},\"android/app/src/main/java/com/twidi/twicc/tts/TtsService.kt\":{\"The active instance was closed. Start speech again to continue.\":\"android.speech.errors.instanceClosed\"},\"android/app/src/main/java/com/twidi/twicc/tts/TtsServiceOwner.kt\":{\"Speech is unavailable. Update the Android app and try again.\":\"android.speech.errors.updateRequired\",\"The active instance changed.\":\"android.speech.errors.instanceChanged\",\"Open a saved instance before starting speech.\":\"android.speech.errors.instanceRequired\",\"Reload this page, then try speech again.\":\"android.speech.errors.staleDocument\",\"Speech playback changed. Try again.\":\"android.speech.errors.playbackChanged\",\"Could not change speech playback. Reload the page and try again.\":\"android.speech.errors.changeFailed\",\"Reopen this instance, then start speech again.\":\"android.speech.errors.credentialsUnavailable\",\"Speech is stopping. Wait a moment, then try again.\":\"android.speech.errors.stopping\",\"Speech could not start. Reload the page and try again.\":\"session.speech.errors.startFailed\",\"Could not reach TwiCC\":\"session.speech.errors.unreachable\",\"This notification belongs to an old speech session.\":\"android.speech.errors.staleSession\",\"Reopen this instance and start speech again.\":\"android.speech.errors.credentialsUnavailable\",\"Authentication expired. Open TwiCC and sign in again.\":\"backend.tts.authenticationExpired\",\"Android stopped speech. Start it again.\":\"android.speech.errors.androidStopped\"},\"android/app/src/gecko/java/com/twidi/twicc/engines/gecko/GeckoBrowserSession.kt\":{\"The HTTPS certificate could not be verified. Check the tunnel certificate and your phone's date.\":\"android.browser.errors.certificate\",\"Cannot reach ${instance.name}. Check your connection and HTTPS tunnel, then retry.\":\"android.browser.errors.unreachable\",\"Native speech is still initializing. Retry speech.\":\"common.android.errors.speechPreparing\"},\"android/app/src/gecko/java/com/twidi/twicc/engines/gecko/GeckoPrompts.kt\":{\"Folder uploads are not available. Select individual files instead.\":\"android.files.errors.folderUnsupported\",\"The selected files could not be read. Try again.\":\"android.files.errors.readFailed\"},\"android/app/src/webview/java/com/twidi/twicc/engines/webview/WebViewBrowserSession.kt\":{\"This page cannot open inside TwiCC. Retry to return to your server.\":\"android.browser.errors.pageBlocked\",\"Cannot reach ${instance.name}. Check your connection and HTTPS tunnel, then retry.\":\"android.browser.errors.unreachable\",\"The server returned HTTP ${response.statusCode}. Check your tunnel or server, then retry.\":\"android.browser.errors.httpStatus\",\"The HTTPS certificate could not be verified. Check the tunnel certificate and your phone's date.\":\"android.browser.errors.certificate\",\"Folder uploads are not available. Select individual files instead.\":\"android.files.errors.folderUnsupported\",\"Native speech requires a WebView with GET_COOKIE_INFO support. Update Android System WebView.\":\"android.speech.errors.cookieSupport\"},\"android/app/src/webview/java/com/twidi/twicc/engines/webview/WebViewEngine.kt\":{\"Update Android System WebView or Chrome to use separate instances.\":\"android.browser.errors.webviewProfiles\"},\"android/policy/src/main/kotlin/com/twidi/twicc/InstanceUrl.kt\":{\"Enter a valid HTTPS address.\":\"android.instances.errors.invalidAddress\",\"Use an HTTPS address, such as https://twicc.example.com.\":\"android.instances.errors.httpsRequired\",\"Use the server address without credentials, a query, or a fragment.\":\"android.instances.errors.originRequired\",\"Use the server root address, without a page path.\":\"android.instances.errors.rootRequired\",\"Enter a valid port number.\":\"android.instances.errors.invalidPort\"},\"android/policy/src/main/kotlin/com/twidi/twicc/tts/TtsState.kt\":{\"Speech stopped. Start playback or turn on timeline reading again.\":\"backend.tts.sessionLost\",\"The audio stopped before the end\":\"session.speech.errors.cut\",\"Could not reach TwiCC\":\"session.speech.errors.unreachable\",\"Speech could not start. Reload the page and try again.\":\"session.speech.errors.startFailed\",\"Authentication expired. Open TwiCC and sign in again.\":\"backend.tts.authenticationExpired\",\"The active instance changed\":\"android.speech.errors.instanceChanged\",\"Speech failed\":\"android.speech.errors.failed\"}}"),
	excludedNativeSources: {
		"android/app/src/main/res/values/strings.xml": [{
			text: "TwiCC",
			reason: "app_name is an intentional product name"
		}],
		"android/app/src/main/java/com/twidi/twicc/AndroidAppBridge.kt": [
			{
				text: "Unsupported Android protocol or request ID",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Missing navigation ID",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Invalid navigation ID",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Unknown Android command",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Missing menu owner",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Missing menu visibility",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Invalid menu owner",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Invalid displayed session",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Invalid displayed session",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			}
		],
		"android/app/src/main/java/com/twidi/twicc/BrowserActivity.kt": [{
			text: "Legacy back handling is enabled in the manifest for this Activity.",
			reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
		}, {
			text: "The platform file picker still uses this Activity result API.",
			reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
		}],
		"android/app/src/main/java/com/twidi/twicc/platform/BrowserDownloads.kt": [{
			text: "Cannot create download",
			reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
		}, {
			text: "Cannot open download",
			reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
		}],
		"android/app/src/main/java/com/twidi/twicc/push/AndroidPush.kt": [{
			text: "${Build.MODEL} · ${instance.name}",
			reason: "Device model and user instance name; no application-owned prose"
		}],
		"android/app/src/main/java/com/twidi/twicc/tts/NativeTtsBridge.kt": [{
			text: "Unknown speech command",
			reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
		}],
		"android/app/src/main/java/com/twidi/twicc/tts/PcmExtractor.kt": [
			{
				text: "Unsupported PCM parameters",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Duplicate PCM parameter",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Unsupported PCM rate or channels",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Speech extraction cancelled",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "The PCM stream ends inside an audio frame",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Speech cannot seek or replay",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			}
		],
		"android/app/src/main/java/com/twidi/twicc/tts/TtsConnection.kt": [
			{
				text: "TTS requires the active HTTPS instance.",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "TTS requires the active HTTPS instance.",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Audio belongs to another instance",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "This audio resource is already open",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Speech audio opening cancelled",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Speech audio opening cancelled",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "<!doctype html",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "TTS ending is empty",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "TTS ending is too large",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Invalid TTS ending",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			}
		],
		"android/app/src/main/java/com/twidi/twicc/tts/TtsJson.kt": [
			{
				text: "TTS command is too large",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "TTS frame is too large",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Not a JSON value",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			}
		],
		"android/app/src/main/java/com/twidi/twicc/tts/TtsPlayer.kt": [
			{
				text: "Speech cannot seek, retry or replay",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Speech audio download cancelled",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Speech response has no Content-Type",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Speech response is closed",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Speech output requires the service main looper",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Speech extraction requires response headers",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Speech response has no Content-Type",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			}
		],
		"android/app/src/main/java/com/twidi/twicc/tts/TtsService.kt": [{
			text: "TTS commands require the service main looper",
			reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
		}],
		"android/app/src/gecko/java/com/twidi/twicc/engines/gecko/GeckoBrowserSession.kt": [
			{
				text: "The browser document is unavailable for cookie export.",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "The cookie export bridge disconnected.",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "The browser document changed.",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Cookie export timed out.",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			}
		],
		"android/app/src/gecko/java/com/twidi/twicc/engines/gecko/GeckoEngine.kt": [{
			text: "GeckoView 159",
			reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
		}],
		"android/app/src/gecko/java/com/twidi/twicc/engines/gecko/GeckoPrompts.kt": [{
			text: "Cannot read file",
			reason: "Internal file-read exception; GeckoPrompts presents android.files.errors.readFailed instead"
		}],
		"android/app/src/webview/java/com/twidi/twicc/engines/webview/WebViewBrowserSession.kt": [
			{
				text: "The browser document is unavailable.",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Cookie export requires the active HTTPS instance.",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "Partitioned authentication cookies are unsupported.",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			},
			{
				text: "WebView returned invalid cookie metadata.",
				reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
			}
		],
		"android/app/src/webview/java/com/twidi/twicc/engines/webview/WebViewEngine.kt": [{
			text: "Android System WebView",
			reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
		}],
		"android/policy/src/main/kotlin/com/twidi/twicc/tts/TtsProtocol.kt": [{
			text: "AudioResource(readingId=$readingId, generation=$generation, audioId=$audioId)",
			reason: "Internal invariant, transport diagnostic, log, or engine product name; keep verbatim"
		}],
		"android/app/src/main/java/com/twidi/twicc/push/PushRegistrationJob.kt": [{
			text: "TwiCC push registration",
			reason: "Worker thread name; never displayed in the interface"
		}]
	}
}, Mg = /* @__PURE__ */ new Map(), Ng = /^-?(?:0|[1-9]\d*)(?:\.(\d+))?$/;
function Pg(e, t) {
	if (typeof e == "number") {
		if (!Number.isFinite(e)) return e;
		let t = Object.is(e, -0) ? "-0" : String(e);
		if (!t.includes("e")) e = t;
		else {
			let [n, r] = t.split("e"), i = n.startsWith("-") ? "-" : "", a = n.replace("-", ""), o = (a.indexOf(".") < 0 ? a.length : a.indexOf(".")) + Number(r), s = a.replace(".", "");
			e = i + (o <= 0 ? `0.${"0".repeat(-o)}${s}` : o >= s.length ? s + "0".repeat(o - s.length) : `${s.slice(0, o)}.${s.slice(o)}`);
		}
	}
	if (typeof e != "string" || !Ng.test(e)) return e;
	let [n, r] = e.split("."), i = n === "-0", a = new Intl.NumberFormat(t), o = a.format(i ? -0 : BigInt(n));
	return r === void 0 ? o : `${o}${a.formatToParts(1.1).find((e) => e.type === "decimal").value}${r}`;
}
function Fg(e, t, n) {
	let r = jg.messages[e]?.numberFormats ?? {};
	return Object.fromEntries(Object.entries(t).map(([e, t]) => [e, r[e] === "decimal" ? Pg(t, n) : t]));
}
function Ig(e) {
	if (!Mg.has(e)) {
		let { ast: t } = wf(e, {
			jit: !0,
			optimize: !1,
			onError: (e) => {
				throw e;
			}
		}), n = t.body.type === 1 ? t.body.cases : [t.body];
		Mg.set(e, n.map((e) => e.items.filter((e) => e.type === 4).map((e) => e.key)));
	}
	return Mg.get(e);
}
function Lg(e, t = Og.global) {
	let n = 0;
	function r(e, i) {
		if (i > 4 || ++n > 64 || !e || typeof e != "object" || Array.isArray(e) || typeof e.key != "string" || !t.te(e.key, "en") || e.count !== void 0 && (typeof e.count != "number" || !Number.isFinite(e.count))) throw Error();
		let a = Object.hasOwn(e, "params") ? e.params : {};
		if (!a || typeof a != "object" || Array.isArray(a)) throw Error();
		let o = Object.fromEntries(Object.entries(a).map(([e, t]) => {
			if (typeof t == "object" && t) return [e, r(t, i + 1)];
			if (t !== null && ![
				"string",
				"number",
				"boolean"
			].includes(typeof t) || typeof t == "number" && !Number.isFinite(t)) throw Error();
			return [e, t];
		})), s = t.te(e.key, t.locale.value) ? t.locale.value : "en", c = t.getLocaleMessage(s)[e.key];
		if (typeof c != "string") throw Error();
		let l = Ig(c), u = Math.abs(typeof a.count == "number" ? a.count : typeof a.n == "number" ? a.n : e.count ?? -1), d = l.length === 1 ? 0 : l.length === 2 ? s === "fr" ? u < 2 ? 0 : 1 : u === 1 ? 0 : 1 : s === "fr" ? u === 0 ? 0 : u === 1 ? 1 : 2 : Math.min(u, 2);
		if (!l[d]) throw Error();
		for (let t of l[d]) {
			let n = o[t] ?? (["count", "n"].includes(t) ? e.count : void 0);
			if (n == null || jg.messages[e.key]?.numberFormats?.[t] === "decimal" && !(typeof n == "number" || typeof n == "string" && Ng.test(n))) throw Error();
		}
		return {
			type: "local-ui-message",
			key: e.key,
			params: o,
			...e.count === void 0 ? {} : { count: e.count }
		};
	}
	try {
		return r(e, 1);
	} catch {
		return null;
	}
}
//#endregion
//#region src/i18n/uiMessageRenderer.js
function Rg(e, t) {
	if (e?.type === "local-ui-message-list") return e.messages.map((e) => Rg(e, t)).join(" — ");
	if (e?.type !== "local-ui-message") return e;
	let n = Object.fromEntries(Object.entries(e.params || {}).map(([e, n]) => [e, n?.type === "local-ui-message" || n?.type === "local-ui-message-list" ? Rg(n, t) : n])), r = typeof n.count == "number" ? n.count : typeof n.n == "number" ? n.n : e.count;
	for (let t of ["count", "n"]) n[t] == null && e.count !== void 0 && jg.messages[e.key]?.numberFormats?.[t] && (n[t] = e.count);
	let i = Fg(e.key, n, t.locale.value);
	for (let e of ["count", "n"]) typeof i[e] == "number" && (i[e] = String(i[e]));
	return t.t(e.key, i, r === void 0 ? {} : r);
}
//#endregion
//#region src/i18n/uiMessages.js
function zg(e, t = {}, n) {
	return {
		type: "local-ui-message",
		key: e,
		params: t,
		...n === void 0 ? {} : { count: n }
	};
}
function Bg(e) {
	return Rg(e, Og.global);
}
function Vg(e, t = {}, n) {
	let r = zg(e, t, n), i = Error(Bg(r));
	return Object.defineProperty(i, "message", {
		configurable: !0,
		get: () => Bg(r)
	}), i.uiMessage = r, i;
}
//#endregion
//#region src/i18n/remoteMessages.js
function Hg(e, t = e?.error ?? e?.message ?? "", n = "ui_message") {
	return Lg(e?.[n] ?? (n === "ui_message" ? e?.error_ui_message : void 0)) ?? t;
}
function Ug(e, t = e?.error ?? e?.message ?? "") {
	let n = Hg(e, e?.error ?? e?.message ?? t), r = n?.type === "local-ui-message" ? Vg(n.key, n.params, n.count) : Error(n);
	return e?.code !== void 0 && (r.code = e.code), e?.status !== void 0 && (r.status = e.status), r;
}
//#endregion
//#region src/utils/androidEnvironment.js
var Wg = /* @__PURE__ */ xn(!1);
function Gg() {
	Wg.value || (Wg.value = !0, globalThis.window?.dispatchEvent(new Event("twicc:android-ready")));
}
function Kg(e) {
	typeof e?.engine == "string" && (/^Gecko/i.test(e.engine) || /WebView/i.test(e.engine)) && typeof e.version == "string" && e.version;
}
//#endregion
//#region src/utils/androidAppClient.js
var qg = "twicc.android.response", Jg = "twicc.android.request", Yg = /* @__PURE__ */ new Set([
	"tts.attach",
	"tts.state",
	"tts.acknowledge",
	"tts.manual",
	"tts.listen",
	"tts.set_muted",
	"tts.disable",
	"tts.skip",
	"tts.stop_all",
	"tts.preferences",
	"tts.set_preferences"
]), Xg = /* @__PURE__ */ new Set([...Yg, "locale.set"]);
function Zg(e, { timeoutMs: t = 1500 } = {}) {
	let n = /* @__PURE__ */ new Map(), r = /* @__PURE__ */ new Set(), i = Math.random().toString(36).slice(2), a = 0, o = !1, s = null, c = {}, l = typeof e.TwiccAndroid?.postMessage == "function" ? e.TwiccAndroid : null;
	l && Gg();
	function u(e) {
		if (o) return;
		if (e?.protocol === 1 && e.event === "stateChanged") {
			for (let e of r) e();
			return;
		}
		if (!e || e.protocol !== 1 || typeof e.id != "string") return;
		let t = n.get(e.id);
		if (t && typeof e.ok == "boolean") {
			if (Gg(), n.delete(e.id), clearTimeout(t.timer), e.ok) t.command === "getState" && (c = e.state?.capabilities ?? {}, Kg(e.state)), t.resolve(e.state ?? null);
			else {
				let n = e.ui_message || typeof e.error == "string" ? Ug(e, Vg("common.android.errors.actionFailed").message) : Vg("common.android.errors.actionFailed");
				e.state !== void 0 && (n.state = e.state), t.reject(n);
			}
		}
	}
	function d(t) {
		t.source === e && t.origin === e.location.origin && (t.data?.channel === qg && u(t.data.response), t.data?.channel === "twicc.android.environment" && t.data.protocol === 1 && typeof t.data.id == "string" && n.get(t.data.id)?.command === "getState" && Gg());
	}
	function f(e) {
		try {
			u(JSON.parse(e.data));
		} catch {}
	}
	return e.addEventListener("message", d), l && (l.onmessage = f), {
		supports(e) {
			return c[e] === 1;
		},
		onStateChanged(e) {
			return o || r.add(e), () => r.delete(e);
		},
		async request(r, c = {}) {
			if (o) return Promise.reject(Vg("common.android.errors.closed"));
			if (l && Xg.has(r)) {
				let n = Date.now() + t;
				for (; !s && !o;) {
					let t = e.__twiccNativeTtsDocument;
					if (typeof t == "string" && t) {
						s = t;
						break;
					}
					if (Date.now() >= n) throw Vg(r === "locale.set" ? "android.language.errors.staleDocument" : "common.android.errors.speechPreparing");
					await new Promise((e) => setTimeout(e, 10));
				}
				if (o) throw Vg("common.android.errors.closed");
			}
			let u = `${i}-${++a}`, d = {
				...c,
				...s && Xg.has(r) ? { documentToken: s } : {},
				protocol: 1,
				id: u,
				command: r
			}, f;
			try {
				f = JSON.stringify(d);
				let e = Yg.has(r) ? 12582912 : 16384;
				if (new TextEncoder().encode(f).byteLength > e) return Promise.reject(Vg("common.android.errors.tooLarge"));
			} catch (e) {
				return console.warn("Android request serialization failed", e), Promise.reject(Vg("common.android.errors.actionFailed"));
			}
			return new Promise((i, a) => {
				let o = setTimeout(() => {
					n.delete(u), a(Vg("common.android.errors.unreachable"));
				}, t);
				n.set(u, {
					resolve: i,
					reject: a,
					timer: o,
					command: r
				});
				try {
					l ? l.postMessage(f) : e.postMessage({
						channel: Jg,
						request: d
					}, e.location.origin);
				} catch (e) {
					clearTimeout(o), n.delete(u), console.warn("Android request transport failed", e), a(Vg("common.android.errors.unreachable"));
				}
			});
		},
		close() {
			o = !0, c = {}, r.clear(), e.removeEventListener("message", d), l?.onmessage === f && (l.onmessage = null);
			for (let e of n.values()) clearTimeout(e.timer), e.reject(Vg("common.android.errors.closed"));
			n.clear();
		}
	};
}
var Qg;
function $g() {
	return Qg ?? (Qg = Zg(window));
}
//#endregion
//#region src/i18n/androidLocale.js
var e_ = xg.map(({ value: e }) => e);
function t_(e) {
	return typeof e?.locale == "string" && Number.isSafeInteger(e.revision) && e.revision >= 0 && Array.isArray(e.supportedLocales) && e.supportedLocales.includes(e.locale) && e.supportedLocales.every((e) => typeof e == "string");
}
function n_({ client: e, document: t, applyLocale: n, readBrowserLocale: r, onCompatibility: i = () => {} }) {
	let a = /* @__PURE__ */ ln({
		mode: "browser",
		locale: "en",
		revision: null,
		supportedLocales: [...e_]
	}), o, s, c = !1, l = !1, u, d = 0, f = 0, p = Promise.resolve(), m = 0, h, g, _ = !0, v = !1;
	function y(e) {
		i(e ? zg(e) : null);
	}
	async function b(e, t, r = !1) {
		if (c || t !== d) return;
		let i = Sg(e) ? e : "en";
		if (h?.locale === i) {
			if (h.status === "pending") return h.promise;
			if (h.status === "success" || !r) return;
		}
		let a = {
			locale: i,
			status: "pending",
			renderedLocale: null,
			promise: null
		};
		h = a, a.promise = Promise.resolve().then(() => n(i)).then((e) => {
			a.renderedLocale = e ?? i, a.status = a.renderedLocale === i ? "success" : "fallback";
		}, (e) => {
			throw a.status = "failed", e;
		}), await a.promise;
	}
	async function x(e, t, n = !1) {
		t_(e) && !c && (u && e.revision < u.revision || (u = {
			...e,
			supportedLocales: [...e.supportedLocales]
		}, t === d && (Object.assign(a, u, { mode: Sg(e.locale) ? "native" : "incompatible" }), y(a.mode === "incompatible" ? "android.language.errors.updateServer" : null), await b(e.locale, t, n))));
	}
	function S() {
		c || (_ ? v = !0 : E().catch((e) => {
			!c && a.mode !== "incompatible" && i(e.uiMessage || zg("common.android.errors.unreachable"));
		}));
	}
	function C() {
		l && t.visibilityState === "visible" && S();
	}
	function w() {
		return o ?? (o = (async () => {
			let n = ++d;
			s = e.onStateChanged(S), t?.addEventListener("visibilitychange", C);
			let o;
			try {
				o = await e.request("getState");
			} catch {}
			if (c) return a;
			if (o?.capabilities?.appLanguage === 1 && t_(o.appLanguage)) for (l = !0, v = !0; v && !c;) {
				v = !1;
				let t = ++d, n;
				try {
					n = await e.request("locale.get");
				} catch (e) {
					await x(u || o.appLanguage, ++d), !c && a.mode !== "incompatible" && i(e.uiMessage || zg("common.android.errors.unreachable"));
					break;
				}
				await x(n, t);
			}
			else {
				a.mode = o ? "incompatible" : "browser";
				let e = r();
				a.locale = Sg(e) ? e : "en", y(o ? "android.language.errors.updateApp" : null), await b(a.locale, n);
			}
			return _ = !1, v && !c && (v = !1, S()), a;
		})());
	}
	function T() {
		return g ?? (g = (async () => {
			let t;
			try {
				t = await e.request("getState");
			} catch {
				return;
			}
			if (c) return;
			if (t?.capabilities?.appLanguage !== 1 || !t_(t.appLanguage)) {
				t && (a.mode = "incompatible", y("android.language.errors.updateApp"));
				return;
			}
			l = !0, ++f;
			let n = ++d;
			try {
				await x(await e.request("locale.get"), n);
			} catch (e) {
				await x(u || t.appLanguage, n), !c && a.mode !== "incompatible" && i(e.uiMessage || zg("common.android.errors.unreachable"));
			}
			a.revision === null && u && await x(u, d), c || Gg();
		})().finally(() => {
			g = null;
		}));
	}
	async function E() {
		if (await w(), c) return;
		if (!l) return T();
		let t = ++d;
		await x(await e.request("locale.get"), t);
	}
	async function D(t) {
		let n = ++f;
		if (await w(), g && await g, c || n !== f) return;
		if (!l) {
			let e = ++d;
			a.locale = Sg(t) ? t : "en", await b(a.locale, e, !0);
			return;
		}
		let r = u.revision, o = m ? p : Promise.resolve();
		++m;
		let s = o.then(async (a) => {
			if (c || n !== f) return a;
			let o = ++d;
			try {
				let i = await e.request("locale.set", {
					locale: t,
					expectedRevision: a?.revision ?? r
				});
				return {
					revision: i.revision,
					rendering: x(i, n === f ? o : -1, !0)
				};
			} catch (e) {
				++f, e.state && await x(e.state, ++d);
				try {
					await E();
				} catch {}
				throw c || i(e.uiMessage || zg("android.language.errors.changed")), e;
			}
		});
		p = s.then((e) => (--m, e), () => {
			--m;
		}), await (await s)?.rendering;
	}
	function O() {
		c = !0, ++d, ++f, s?.(), t?.removeEventListener("visibilitychange", C);
	}
	return {
		initialize: w,
		select: D,
		reconcile: E,
		dispose: O
	};
}
var r_ = /* @__PURE__ */ Sn(null), i_ = /* @__PURE__ */ Sn(null), a_;
function o_() {
	return a_ || (a_ = n_({
		client: $g(),
		document: globalThis.document,
		applyLocale: (e) => Ag(e),
		readBrowserLocale: Cg,
		onCompatibility: (e) => {
			i_.value = e;
		}
	}), globalThis.window?.addEventListener("pagehide", (e) => {
		e.persisted || a_.dispose();
	})), a_;
}
async function s_() {
	let e = await o_().initialize();
	return r_.value = e, (e.mode === "native" || e.mode === "incompatible" && e.revision !== null) && Gg(), e;
}
async function c_(e) {
	await s_(), await o_().select(e);
}
//#endregion
export { n_ as createAndroidLocaleController, s_ as initializeInterfaceLocale, i_ as interfaceLocaleCompatibility, r_ as interfaceLocaleState, c_ as selectInterfaceLocale };
