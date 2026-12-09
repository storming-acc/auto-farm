'use strict';
/* TextPress — text-only compression engine (all local, no network) */

const $ = (id) => document.getElementById(id);
const enc = new TextEncoder();
const dec = new TextDecoder();
const bytesOf = (s) => enc.encode(s).length;
const esc = (s) => s.replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

/* ---------- helpers ---------- */
function collapseSpaces(line){ return line.replace(/[ \t]{2,}/g,' '); }

const Compressors = {
  /* ===== CLEAN (lossless) ===== */
  'smart-clean': {
    label:'Smart Clean', group:'Clean', type:'Lossless',
    desc:'Lossless cleanup: trims trailing spaces, collapses 3+ blank lines to one, normalizes line endings and repeated spaces. Meaning and words never change.',
    compress(t){
      if(!t) return '';
      t = t.replace(/\r\n?/g,'\n');
      const lines = t.split('\n').map(l => collapseSpaces(l.replace(/[ \t]+$/,'')));
      // collapse 3+ consecutive blank lines -> 1 blank line
      const out=[]; let blanks=0;
      for(const l of lines){ if(l.trim()===''){ blanks++; if(blanks<=1) out.push(l); } else { blanks=0; out.push(l); } }
      while(out.length && out[0].trim()==='') out.shift();
      while(out.length && out[out.length-1].trim()==='') out.pop();
      return out.join('\n');
    }
  },
  'remove-duplicates': {
    label:'Remove Duplicate Lines', group:'Clean', type:'Lossless',
    desc:'Keeps only the first occurrence of each line (order preserved). Ideal for logs, lists and pasted data with repeats.',
    compress(t){
      if(!t) return '';
      const seen=new Set(); const out=[];
      for(const l of t.replace(/\r\n?/g,'\n').split('\n')){
        if(!seen.has(l)){ seen.add(l); out.push(l); }
      }
      return out.join('\n');
    }
  },
  'minify-json': {
    label:'Minify JSON', group:'Minify', type:'Lossless',
    desc:'Parses JSON and re-serializes it with no whitespace. Same data, smallest valid form. Shows an error if the input is not valid JSON.',
    compress(t){
      if(!t.trim()) return '';
      return JSON.stringify(JSON.parse(t));
    }
  },
  'minify-code': {
    label:'Minify Code', group:'Minify', type:'Lossless',
    desc:'Strips // and /* */ comments, removes blank lines and collapses whitespace. Language-agnostic heuristic — check output for string literals.',
    compress(t){
      if(!t) return '';
      let out='', i=0, inStr=null, inLine=false, inBlock=false;
      while(i<t.length){
        const c=t[i], n=t[i+1]||'';
        if(inLine){ if(c==='\n'){ inLine=false; out+=c; } i++; continue; }
        if(inBlock){ if(c==='*'&&n==='/'){ inBlock=false; i+=2; } else i++; continue; }
        if(inStr){ out+=c; if(c==='\\'){ out+=n; i+=2; continue; } if(c===inStr) inStr=null; i++; continue; }
        if(c==='"'||c==="'"||c==='`'){ inStr=c; out+=c; i++; continue; }
        if(c==='/'&&n==='/'){ inLine=true; i+=2; continue; }
        if(c==='/'&&n==='*'){ inBlock=true; i+=2; continue; }
        out+=c; i++;
      }
      return out.split('\n').map(l=>collapseSpaces(l.trim())).filter(l=>l!=='').join('\n');
    }
  },
  'strip-html': {
    label:'Strip HTML Tags', group:'Minify', type:'Lossy',
    desc:'Removes <script>/<style> blocks and all tags, decodes HTML entities, collapses whitespace. Keeps the readable text only.',
    compress(t){
      if(!t) return '';
      let s=t.replace(/<script[\s\S]*?<\/script>/gi,' ').replace(/<style[\s\S]*?<\/style>/gi,' ');
      s=s.replace(/<[^>]*>/g,' ');
      s=s.replace(/&#(\d+);/g,(_,n)=>String.fromCodePoint(+n))
         .replace(/&#x([0-9a-f]+);/gi,(_,n)=>String.fromCodePoint(parseInt(n,16)))
         .replace(/&nbsp;/gi,' ').replace(/&lt;/gi,'<').replace(/&gt;/gi,'>')
         .replace(/&quot;/gi,'"').replace(/&#39;|&apos;/gi,"'").replace(/&amp;/gi,'&');
      return s.replace(/[ \t]+/g,' ').replace(/\n{3,}/g,'\n\n').replace(/[ \t]*\n[ \t]*/g,'\n').trim();
    }
  },

  'auto': {
    label:'Auto — best setting', group:'Compress', type:'Reversible',
    desc:'Tries the reversible pipelines that can actually win (dedupe → gzip, gzip, rle, lz77 on small input) and keeps the smallest. Skips expensive candidates that cannot beat gzip on large text, so it stays fast. Nothing is ever deleted — still fully restorable.',
    async compress(t){
      if(!t) return '';
      // Only byte-exact reversible modes may appear here (clean/minify are lossless but not restorable).
      // Fast path: gzip is cheap; dedupe is only attempted when the text actually repeats, and
      // the slow/expensive candidates (rle, lz77, dictionary) only run on small inputs.
      const big = t.length > 262144;
      const cands = [];
      // lower bound on duplication: how many of the first 20k lines are distinct
      let ratio = 1;
      if(!big || t.indexOf('\n') >= 0){
        const sample = t.split('\n', 20001).slice(0, 20000);
        const nonEmpty = sample.filter(l=>l).length;
        if(nonEmpty >= 200) ratio = new Set(sample).size / nonEmpty;
      }
      cands.push(['gzip', await Compressors['gzip'].compress(t)]);
      if(ratio < 0.9) cands.push(['dedupe+gzip', await Compressors['gzip'].compress(await Compressors['dedupe'].compress(t))]);
      if(!big){
        cands.push(['dedupe', await Compressors['dedupe'].compress(t)]);
        cands.push(['rle', await Compressors['rle'].compress(t)]);
        cands.push(['dictionary', await Compressors['dictionary'].compress(t)]);
        if(t.length <= 2048) cands.push(['lz77', await Compressors['lz77'].compress(t)]);
      }
      cands.sort((a,b)=>bytesOf(a[1])-bytesOf(b[1]));
      const [key, best] = cands[0];
      return 'AUTO1:'+key.split('+').join(',')+'\n'+best;
    },
    async decompress(s){
      if(!s) return '';
      if(!s.startsWith('AUTO1:')) throw new Error('Not auto-compressed data');
      const nl=s.indexOf('\n'); const steps=s.slice(6,nl).split(',').reverse();
      let cur=s.slice(nl+1);
      for(const st of steps){ if(!Compressors[st]||!Compressors[st].decompress) throw new Error('Unknown step '+st); cur=await Compressors[st].decompress(cur); }
      return cur;
    }
  },

  'dedupe': {
    label:'Dedupe (reversible)', group:'Compress', type:'Reversible',
    desc:'Replaces repeated lines with short back-references instead of deleting them — nothing is lost. Every duplicate stays recoverable. Best for dumps, logs, exports, key lists.',
    compress(t){
      if(!t) return '';
      const lines=t.split('\n'); const idx={}; const table=[]; const ids=[];
      for(const l of lines){
        if(Object.prototype.hasOwnProperty.call(idx,l)){ ids.push(idx[l]); }
        else { idx[l]=table.length; table.push(l); ids.push(table.length-1); }
      }
      const escTable=table.map(l=>l.split('\\').join('\\\\').split('\u0000').join('\\0'));
      let out='LINEDUP1\n'+table.length+'\n'+escTable.join('\u0000')+'\n';
      // pack id list as base36, repeated ids collapse well
      out+=ids.map(n=>n.toString(36)).join(' ')+'\n';
      out+=lines.length+'\n';
      return out;
    },
    decompress(s){
      if(!s) return '';
      if(!s.startsWith('LINEDUP1\n')) throw new Error('Not dedupe data');
      const p1=s.indexOf('\n',9); const count=parseInt(s.slice(9,p1),10);
      const p2=s.indexOf('\n',p1+1);
      const table=count?s.slice(p1+1,p2).split('\u0000').map(l=>l.split('\\0').join('\u0000').split('\\\\').join('\\')):[];
      const p3=s.indexOf('\n',p2+1);
      const idsRaw=s.slice(p2+1,p3).trim();
      if(!idsRaw) return '';
      return idsRaw.split(' ').map(x=>table[parseInt(x,36)]).join('\n');
    }
  },

  /* ===== COMPRESS (reversible) ===== */
  'lz77': {
    label:'LZ77', group:'Compress', type:'Reversible',
    desc:'Classic LZ77 sliding-window compression. Literals are plain chars; matches are <distance,length>. Fully reversible with Decompress.',
    compress(t){
      if(!t) return '';
      const W=4096, MAX=258, MIN=3; let out='LZ77:'; let i=0;
      while(i<t.length){
        let bestLen=0, bestDist=0;
        const start=Math.max(0,i-W);
        for(let j=start;j<i;j++){
          let l=0; while(i+l<t.length && l<MAX && t[j+l]===t[i+l]) l++;
          if(l>bestLen){ bestLen=l; bestDist=i-j; }
        }
        if(bestLen>=MIN){ out+='<'+bestDist+','+bestLen+'>'; i+=bestLen; }
        else { const c=t[i]; out+=(c==='\\'||c==='<')?'\\'+c:c; i++; }
      }
      return out;
    },
    decompress(s){
      if(!s) return '';
      if(!s.startsWith('LZ77:')) throw new Error('Not LZ77 data (missing LZ77: prefix)');
      s=s.slice(5); let out='', i=0;
      while(i<s.length){
        if(s[i]==='\\'){ out+=s[i+1]??''; i+=2; continue; }
        if(s[i]==='<'){ const end=s.indexOf('>',i); if(end<0) throw new Error('Bad LZ77 token'); const [d,l]=s.slice(i+1,end).split(',').map(Number);
          for(let k=0;k<l;k++) out+=out[out.length-d]; i=end+1; continue; }
        out+=s[i]; i++;
      }
      return out;
    }
  },
  'huffman': {
    label:'Huffman Coding', group:'Compress', type:'Reversible',
    desc:'Builds an optimal prefix code from character frequencies. Output = codebook header + bitstream. Fully reversible.',
    compress(t){
      if(!t) return '';
      const freq={}; for(const c of t) freq[c]=(freq[c]||0)+1;
      let nodes=Object.entries(freq).map(([ch,f])=>({ch,f,left:null,right:null}));
      if(nodes.length===1){ const code='0'; return 'HUFFMANv1\n'+JSON.stringify({[nodes[0].ch]:code})+'\n'+code.repeat(t.length); }
      while(nodes.length>1){ nodes.sort((a,b)=>a.f-b.f); const a=nodes.shift(), b=nodes.shift(); nodes.push({ch:null,f:a.f+b.f,left:a,right:b}); }
      const codes={};
      (function walk(n,p){ if(n.ch!==null){ codes[n.ch]=p||'0'; return; } walk(n.left,p+'0'); walk(n.right,p+'1'); })(nodes[0],'');
      let bits=''; for(const c of t) bits+=codes[c];
      return 'HUFFMANv1\n'+JSON.stringify(codes)+'\n'+bits;
    },
    decompress(s){
      if(!s) return '';
      const parts=s.split('\n'); if(parts[0]!=='HUFFMANv1') throw new Error('Not Huffman data');
      const codes=JSON.parse(parts[1]); const bits=parts.slice(2).join('\n');
      const rev={}; for(const [ch,code] of Object.entries(codes)) rev[code]=ch;
      let out='', cur='';
      for(const b of bits){ if(b!=='0'&&b!=='1') continue; cur+=b; if(rev[cur]!==undefined){ out+=rev[cur]; cur=''; } }
      return out;
    }
  },
  'lzw': {
    label:'LZW', group:'Compress', type:'Reversible',
    desc:'Lempel–Ziv–Welch dictionary compression. Output = alphabet header + comma-separated codes. Fully reversible.',
    compress(t){
      if(!t) return '';
      const alphabet=[...new Set(t)];
      const dict=new Map(alphabet.map((c,i)=>[c,i])); let next=alphabet.length;
      const codes=[]; let w='';
      for(const c of t){ const wc=w+c; if(dict.has(wc)) w=wc; else { codes.push(dict.get(w)); dict.set(wc,next++); w=c; } }
      if(w) codes.push(dict.get(w));
      return 'LZWv1\n'+JSON.stringify(alphabet)+'\n'+codes.join(',');
    },
    decompress(s){
      if(!s) return '';
      const parts=s.split('\n'); if(parts[0]!=='LZWv1') throw new Error('Not LZW data');
      const dict=JSON.parse(parts[1]); const codes=parts.slice(2).join(',').split(',').filter(x=>x!=='').map(Number);
      if(!codes.length) return '';
      let w=dict[codes[0]], out=w;
      for(let i=1;i<codes.length;i++){ const k=codes[i]; const entry=dict[k]!==undefined?dict[k]:w+w[0]; out+=entry; dict.push(w+entry[0]); w=entry; }
      return out;
    }
  },
  'rle': {
    label:'Run-Length (RLE)', group:'Compress', type:'Reversible',
    desc:'Encodes runs as count+char (aaaaa → 5a). Best on repetitive text. Digits and backslashes are escaped. Fully reversible.',
    compress(t){
      if(!t) return '';
      let out='RLE:'; let i=0;
      while(i<t.length){ let j=i; while(j<t.length&&t[j]===t[i]) j++; const c=t[i]; out+=(j-i)+((/[0-9\\]/.test(c))?'\\'+c:c); i=j; }
      return out;
    },
    decompress(s){
      if(!s) return '';
      if(!s.startsWith('RLE:')) throw new Error('Not RLE data');
      s=s.slice(4); let out='', i=0;
      while(i<s.length){ let num=''; while(i<s.length&&/[0-9]/.test(s[i])) num+=s[i++]; if(!num) throw new Error('Bad RLE data');
        let c=s[i++]; if(c==='\\') c=s[i++]; out+=c.repeat(parseInt(num,10)); }
      return out;
    }
  },
  'gzip': {
    label:'Gzip (Base64)', group:'Compress', type:'Reversible',
    desc:'Real gzip via the browser CompressionStream API, Base64-encoded for copy/paste. Best ratio on long text. Fully reversible.',
    async compress(t){
      if(!t) return '';
      const stream=new Blob([t]).stream().pipeThrough(new CompressionStream('gzip'));
      const buf=await new Response(stream).arrayBuffer();
      let bin=''; const b=new Uint8Array(buf); for(let i=0;i<b.length;i+=8192) bin+=String.fromCharCode(...b.subarray(i,i+8192));
      return 'GZIP:'+btoa(bin);
    },
    async decompress(s){
      if(!s) return '';
      if(!s.startsWith('GZIP:')) throw new Error('Not Gzip data');
      const bin=atob(s.slice(5).trim()); const bytes=Uint8Array.from(bin,c=>c.charCodeAt(0));
      const stream=new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
      return await new Response(stream).text();
    }
  },
  'xz': {
    label:'XZ', group:'Compress', type:'Reversible', browser:false,
    desc:'The best ratio on large logs, but browsers have no xz codec — CompressionStream only does gzip and deflate. Use textpress.py for this mode: python3 textpress.py encode -i big.txt -o big.az -m xz',
    compress(t){ throw new Error('xz needs the Python tool: python3 textpress.py encode -i big.txt -o big.az -m xz'); },
    decompress(s){ throw new Error('xz needs the Python tool: python3 textpress.py decode -i big.az -o out.txt'); }
  },
  'dictionary': {
    label:'Word Dictionary', group:'Compress', type:'Reversible',
    desc:'Replaces frequent words with short codes (§a§, §b§…). Header holds the dictionary. Fully reversible, great for prose.',
    compress(t){
      if(!t) return '';
      const words=t.match(/[A-Za-z]{3,}/g)||[]; const freq={};
      for(const w of words) freq[w]=(freq[w]||0)+1;
      const sorted=Object.entries(freq).sort((a,b)=>b[1]-a[1]);
      const dict={}; const codes=[]; let n=0;
      const nextCode=()=>{ let s='', x=n++; do{ s=String.fromCharCode(97+(x%26))+s; x=Math.floor(x/26)-1; }while(x>=0); return s; };
      for(const [w,f] of sorted){ const code=nextCode(); const saved=(w.length-code.length-2)*f; if(saved<=0) break; dict[w]=code; codes.push(code); }
      const encoded=t.replace(/[A-Za-z]{3,}/g,(w)=>dict[w]?('§'+dict[w]+'§'):w);
      return 'DICTv1\n'+JSON.stringify(dict)+'\n'+encoded;
    },
    decompress(s){
      if(!s) return '';
      const parts=s.split('\n'); if(parts[0]!=='DICTv1') throw new Error('Not dictionary data');
      const dict=JSON.parse(parts[1]); const rev={}; for(const [w,c] of Object.entries(dict)) rev[c]=w;
      return parts.slice(2).join('\n').replace(/§([a-z]+)§/g,(_,c)=>rev[c]??('§'+c+'§'));
    }
  },

  /* ===== SHRINK (lossy) ===== */
  'abbreviate': {
    label:'Abbreviate Words', group:'Shrink', type:'Lossy',
    desc:'Lossy: swaps common long words for short forms (because→bcuz, information→info…). Smallest prose, not reversible.',
    compress(t){
      const map={because:'bcuz',information:'info',approximately:'approx',development:'dev',management:'mgmt',government:'govt',environment:'env',experience:'exp',important:'imp',different:'diff',available:'avail',business:'biz',computer:'comp',technology:'tech',something:'sth',everything:'evrythg',understand:'understd',understanding:'understndg',people:'ppl',about:'abt',after:'aftr',before:'b4',between:'btwn',through:'thru',without:'w/o',within:'w/in',however:'hwever',therefore:'there4',available2:'avail',reference:'ref',description:'desc',function:'func',parameter:'param',argument:'arg',return:'ret',value:'val',number:'num',string:'str',object:'obj',array:'arr',message:'msg',error:'err',warning:'warn',success:'succ',failure:'fail',password:'pwd',username:'usr',address:'addr',number2:'no',example:'eg',forexample:'e.g.',etcetera:'etc',versus:'vs',with:'w',and:'&',to:'2',you:'u',are:'r',be:'b',why:'y',right:'rt',great:'gr8',later:'l8r',before2:'b4',night:'nite',please:'pls',thanks:'thx',thankyou:'ty',hello:'hi',world:'wrld',friend:'frnd',friends:'frnds',family:'fam',school:'sch',teacher:'tchr',student:'stdnt',question:'q',answer:'ans',problem:'prob',solution:'sol',result:'res',reason:'rsn',system:'sys',program:'prog',software:'sw',hardware:'hw',internet:'net',website:'site',application:'app',document:'doc',file:'fl',folder:'fldr',picture:'pic',video:'vid',music:'mus',movie:'mov',picture2:'pic'};
      return t.replace(/[A-Za-z]+/g,(w)=>{ const k=w.toLowerCase(); return map[k]??w; });
    }
  },
  'remove-filler': {
    label:'Remove Filler Words', group:'Shrink', type:'Lossy',
    desc:'Lossy: strips filler (very, really, just, actually, basically…) and collapses the gaps. Tightens prose without changing meaning much.',
    compress(t){
      const filler=['very','really','just','actually','basically','literally','quite','rather','somewhat','actually','honestly','seriously','totally','completely','absolutely','definitely','certainly','obviously','clearly','simply','merely','mostly','mainly','generally','usually','typically','in fact','of course','needless to say','as a matter of fact','at the end of the day','in other words','for all intents and purposes'];
      let s=t;
      for(const f of filler.sort((a,b)=>b.length-a.length)) s=s.replace(new RegExp('\\b'+f.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')+'\\b','gi'),'');
      return s.replace(/[ \t]{2,}/g,' ').replace(/[ \t]+\n/g,'\n').replace(/\n{3,}/g,'\n\n').replace(/ ([,.!?;:])/g,'$1').trim();
    }
  },
  'aggressive': {
    label:'Aggressive Shrink', group:'Shrink', type:'Lossy',
    desc:'Lossy maximum shrink: lowercase, strips punctuation, removes filler + duplicate consecutive words, collapses spaces. For notes & search keys.',
    compress(t){
      let s=t.toLowerCase().replace(/[^\p{L}\p{N}\s]/gu,' ');
      const filler=new Set(['very','really','just','actually','basically','literally','quite','rather','somewhat','honestly','seriously','totally','completely','absolutely','definitely','certainly','obviously','clearly','simply','merely','the','a','an','and','or','but','of','to','in','on','for','with','at','by','is','are','was','were','be','been','it','this','that','these','those','i','you','he','she','we','they']);
      const words=s.split(/\s+/).filter(Boolean).filter(w=>!filler.has(w));
      const dedup=[]; for(const w of words){ if(dedup[dedup.length-1]!==w) dedup.push(w); }
      return dedup.join(' ');
    }
  }
};
const MODE_ORDER=['smart-clean','remove-duplicates','minify-json','minify-code','strip-html','auto','xz','dedupe','lz77','huffman','lzw','rle','gzip','dictionary','abbreviate','remove-filler','aggressive'];

/* ---------- UI ---------- */
const SAMPLES={
  prose:"The quick brown fox jumps over the lazy dog. Pack my box with five dozen liquor jugs.\n\n"+
        "This is a plain, ordinary paragraph of English prose — the kind of text people actually paste into a compressor. "+
        "It has repeated words, repeated phrases, extra spaces, and more than one blank line.\n\n\n\n"+
        "It has repeated words, repeated phrases, extra spaces, and more than one blank line. "+
        "Compressing text should be simple: pick a mode, watch the numbers, copy the result.",
  json:JSON.stringify({name:"TextPress",version:1,features:["smart clean","minify","lz77","huffman","gzip"],
       private:true,nested:{a:1,b:[1,2,3],c:"hello world"}}, null, 2),
  code:"function   add(a, b) {\n  // add two numbers\n  const result = a + b;\n\n  return result;\n}\n\n/* block comment */\nconst  nums = [1, 2, 3].map(function (n) { return n * 2; });\n",
  repetitive:"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n"+
       "This line repeats.\nThis line repeats.\nThis line repeats.\nThis line repeats.\n"+
       "0000000000000000000000000000000000000000"+"1111111111111111111111111111111111111111"+
       "aaaaaaaaaaabbbbbbbbbbccccccccccaaaaaaaaaaabbbbbbbbbbcccccccccc"
};

const modeSelect=$('modeSelect'), inputEl=$('inputText'), outputEl=$('outputText');
(function buildModes(){
  const groups={}; MODE_ORDER.forEach(k=>{ const m=Compressors[k]; (groups[m.group]=groups[m.group]||[]).push([k,m]); });
  for(const [g,items] of Object.entries(groups)){ const og=document.createElement('optgroup'); og.label=g;
    for(const [k,m] of items){ const o=document.createElement('option'); o.value=k;
      o.textContent=m.label+'  ·  '+m.type+(m.browser===false?'  ·  Python only':''); og.appendChild(o); }
    modeSelect.appendChild(og); }
})();
function currentMode(){ return Compressors[modeSelect.value]; }
/* ---------- verification gate: never hand over output that can't be restored ---------- */
async function sha256Hex(str){
  if(globalThis.crypto && crypto.subtle){
    const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(str));
    return [...new Uint8Array(buf)].map(b=>b.toString(16).padStart(2,'0')).join('');
  }
  // tiny fallback (no SubtleCrypto, e.g. file:// in some browsers)
  let h1=0x811c9dc5, h2=0x01000193;
  for(let i=0;i<str.length;i++){ const c=str.charCodeAt(i); h1=(h1^c)*16777619>>>0; h2=(h2+c*2654435761>>>0)>>>0; }
  return 'fnv:'+h1.toString(16).padStart(8,'0')+h2.toString(16).padStart(8,'0');
}
async function verifyOutput(text, out, m){
  if(!m.decompress) return {ok:false, lossy:true, reason:'mode is '+m.type.toLowerCase()+', not reversible'};
  try{
    const restored = await m.decompress(out);
    const a = await sha256Hex(text), b = await sha256Hex(restored);
    if(restored === text) return {ok:true, hash:a, exact:true};
    if(a === b) return {ok:true, hash:a, exact:true};
    return {ok:false, hash:a, reason:'decoded output differs from the input ('+restored.length+' vs '+text.length+' chars)'};
  }catch(e){ return {ok:false, reason:'output does not decode: '+e.message}; }
}
function setVerifyBadge(v){
  const el=$('verifyBadge'); if(!el) return;
  if(!v){ el.hidden=true; return; }
  el.hidden=false;
  if(v.ok){ el.className='verify-badge ok'; el.textContent='✓ verified — restores exactly'; el.title='sha256 '+v.hash; }
  else if(v.lossy){ el.className='verify-badge lossy'; el.textContent='lossy — cannot be restored'; el.title=v.reason; }
  else { el.className='verify-badge bad'; el.textContent='⚠ NOT verified'; el.title=v.reason; }
}

function refreshModeInfo(){
  const m=currentMode(); $('modeDesc').textContent=m.desc;
  const b=$('modeBadge'); b.textContent=m.type; b.className='badge'+(m.type==='Reversible'?' reversible':m.type==='Lossy'?' lossy':'');
  $('decompressBtn').hidden=!m.decompress;
}
function stats(s){ return {chars:s.length, bytes:bytesOf(s), words:s.trim()?s.trim().split(/\s+/).length:0, lines:s?s.split('\n').length:0}; }
function updateStats(orig,out,ms){
  const a=stats(orig), b=stats(out);
  $('statOriginal').innerHTML=a.chars.toLocaleString()+' <small>chars</small>';
  $('statOriginalSub').textContent=a.bytes.toLocaleString()+' bytes · '+a.words.toLocaleString()+' words · '+a.lines.toLocaleString()+' lines';
  $('statCompressed').innerHTML=b.chars.toLocaleString()+' <small>chars</small>';
  $('statCompressedSub').textContent=b.bytes.toLocaleString()+' bytes · '+b.words.toLocaleString()+' words · '+b.lines.toLocaleString()+' lines';
  const saved=a.bytes?Math.max(0,(1-b.bytes/a.bytes)*100):0;
  $('statSaved').textContent=saved.toFixed(1)+'%';
  $('barFill').style.width=Math.min(100,saved)+'%';
  $('statSavedSub').textContent=a.bytes?('−'+(a.bytes-b.bytes).toLocaleString()+' bytes'):'—';
  $('statRatio').textContent=a.bytes?(a.bytes/Math.max(1,b.bytes)).toFixed(2)+'×':'1.00×';
  $('statTime').textContent=ms!=null?('Compressed in '+ms.toFixed(1)+' ms'):'Ready';
  $('inCount').textContent=a.chars.toLocaleString()+' chars';
  $('outCount').textContent=b.chars.toLocaleString()+' chars';
}
let toastTimer;
function toast(msg){ const t=$('toast'); t.textContent=msg; t.classList.add('show'); clearTimeout(toastTimer); toastTimer=setTimeout(()=>t.classList.remove('show'),2200); }

async function runCompress(){
  const text=inputEl.value; const m=currentMode();
  if(!text){ outputEl.value=''; updateStats('','',null); setVerifyBadge(null); return; }
  const t0=performance.now();
  try{
    const out=await m.compress(text);
    const v=await verifyOutput(text,out,m);
    if(!v.ok && !v.lossy){
      // GATE: do not hand over output that cannot be restored
      outputEl.value='';
      updateStats(text,'',performance.now()-t0);
      setVerifyBadge(v);
      $('outFoot').textContent='⚠ Blocked — output failed verification, nothing was produced';
      toast('⚠ Verification failed: '+v.reason);
      return;
    }
    outputEl.value=out;
    updateStats(text,out,performance.now()-t0);
    setVerifyBadge(v);
    const hLabel = v.hash ? ((v.hash.startsWith('fnv:')?'fast-hash ':'sha256 ')+v.hash.replace('fnv:','').slice(0,12)+'…') : '';
    $('outFoot').textContent='Done · '+m.label+' · '+m.type+(v.ok?' · ✓ verified':'')+(hLabel?' · '+hLabel:'');
  }catch(e){
    outputEl.value='⚠ '+e.message+'\n\nTip: this mode needs valid input (e.g. Minify JSON needs real JSON). Try Smart Clean instead.';
    updateStats(text,outputEl.value,performance.now()-t0); setVerifyBadge(null);
  }
}
const PREFIXES={auto:'AUTO1:',dedupe:'LINEDUP1',lz77:'LZ77:',huffman:'HUFFMANv1',lzw:'LZWv1',rle:'RLE:',gzip:'GZIP:',dictionary:'DICTv1'};
function modeKey(){ return modeSelect.value; }
function looksCompressed(t){ const p=PREFIXES[modeKey()]; return !!p && !!t && t.trimStart().startsWith(p); }

async function runDecompress(){
  const m=currentMode();
  if(!m.decompress){ toast('This mode is not reversible — pick LZ77, Huffman, LZW, RLE, Gzip or Dictionary'); return; }
  // accept compressed text from either box: Output (just compressed) or Input (pasted back)
  let src=null, where='';
  if(looksCompressed(outputEl.value)){ src=outputEl.value; where='output'; }
  else if(looksCompressed(inputEl.value)){ src=inputEl.value; where='input'; }
  if(!src){ toast('No '+PREFIXES[modeKey()]+' data found in Input or Output'); return; }
  const t0=performance.now();
  try{
    const out=await m.decompress(src);
    if(where==='output'){ inputEl.value=src; }   // keep the compressed source visible in Input
    outputEl.value=out;
    updateStats(src,out,performance.now()-t0);
    setVerifyBadge({ok:true, hash:await sha256Hex(out)});
    $('outFoot').textContent='Decompressed · '+m.label+' · restored '+out.length.toLocaleString()+' chars';
    toast('Decompressed ✓ restored '+out.length.toLocaleString()+' chars');
  }catch(e){ toast('⚠ '+e.message); }
}

async function runCompare(){
  const text=inputEl.value; if(!text) return toast('Paste some text first');
  $('compareSection').hidden=false; $('compareBody').innerHTML='<tr><td colspan="7">Running all modes…</td></tr>';
  const rows=[];
  for(const k of MODE_ORDER){ const m=Compressors[k]; const t0=performance.now();
    try{ const out=await m.compress(text); rows.push({k,label:m.label,type:m.type,out,ms:performance.now()-t0}); }
    catch(e){ rows.push({k,label:m.label,type:m.type,out:null,err:e.message}); } }
  rows.sort((a,b)=>(a.out==null?1e18:bytesOf(a.out))-(b.out==null?1e18:bytesOf(b.out)));
  const origBytes=bytesOf(text);
  $('compareBody').innerHTML=rows.map((r,i)=>{
    if(r.out==null) return '<tr><td>'+(i+1)+'</td><td><strong>'+esc(r.label)+'</strong></td><td>'+r.type+'</td><td colspan="3" style="color:var(--red)">'+esc(r.err)+'</td><td></td></tr>';
    const b=bytesOf(r.out), saved=origBytes?((1-b/origBytes)*100):0;
    return '<tr class="'+(i===0?'best':'')+'"><td>'+(i+1)+(i===0?' 🏆':'')+'</td><td><strong>'+esc(r.label)+'</strong></td><td>'+r.type+'</td><td>'+r.out.length.toLocaleString()+'</td><td>'+b.toLocaleString()+'</td><td>'+saved.toFixed(1)+'%</td><td><button class="use-btn" data-use="'+r.k+'">Use</button></td></tr>';
  }).join('');
  $('compareBody').querySelectorAll('[data-use]').forEach(btn=>btn.addEventListener('click',()=>{ modeSelect.value=btn.dataset.use; refreshModeInfo(); runCompress(); $('compareSection').scrollIntoView?.({behavior:'smooth'}); }));
  $('compareSection').scrollIntoView?.({behavior:'smooth'});
}
$('compareBtnTop').addEventListener('click',runCompare);
$('closeCompare').addEventListener('click',()=>$('compareSection').hidden=true);

/* ---------- clipboard & file helpers ---------- */
async function copyText(text){
  if(!text) return toast('Nothing to copy yet');
  try{ await navigator.clipboard.writeText(text); toast('Copied '+text.length.toLocaleString()+' chars ✓'); }
  catch{ const ta=document.createElement('textarea'); ta.value=text; document.body.appendChild(ta); ta.select();
    try{ document.execCommand('copy'); toast('Copied ✓'); }catch{ toast('Copy blocked — select the text manually'); }
    ta.remove(); }
}
function download(name,text){
  const blob=new Blob([text],{type:'text/plain;charset=utf-8'});
  const a=document.createElement('a'); a.href=URL.createObjectURL(blob); a.download=name;
  document.body.appendChild(a); a.click(); a.remove(); setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  toast('Downloaded '+name);
}

/* ---------- event wiring ---------- */
let debounce;
inputEl.addEventListener('input',()=>{ updateStats(inputEl.value,outputEl.value,null); clearTimeout(debounce); if($('liveToggle').checked) debounce=setTimeout(runCompress,280); });
modeSelect.addEventListener('change',()=>{ refreshModeInfo(); runCompress(); });
$('compressBtn').addEventListener('click',runCompress);
$('decompressBtn').addEventListener('click',runDecompress);
$('swapBtn').addEventListener('click',()=>{ if(!outputEl.value) return toast('Nothing to swap yet'); inputEl.value=outputEl.value; outputEl.value=''; runCompress(); toast('Output → Input'); });
$('clearBtn').addEventListener('click',()=>{ inputEl.value=''; outputEl.value=''; updateStats('','',null); inputEl.focus(); });
$('outCopy').addEventListener('click',()=>copyText(outputEl.value));
$('inCopy').addEventListener('click',()=>copyText(inputEl.value));
$('outDownload').addEventListener('click',()=>outputEl.value&&download('compressed.txt',outputEl.value));
$('inDownload').addEventListener('click',()=>inputEl.value&&download('input.txt',inputEl.value));
$('pasteBtn').addEventListener('click',async()=>{ try{ inputEl.value=await navigator.clipboard.readText(); runCompress(); }catch{ toast('Clipboard blocked — press Ctrl+V in the Input box'); inputEl.focus(); } });
$('uploadBtn').addEventListener('click',()=>$('fileInput').click());
$('fileInput').addEventListener('change',async(e)=>{ const f=e.target.files[0]; if(f){ inputEl.value=await f.text(); runCompress(); toast('Loaded '+f.name); } e.target.value=''; });
['dragover','dragleave','drop'].forEach(ev=>window.addEventListener(ev,(e)=>{ e.preventDefault(); $('dropOverlay').classList.toggle('show',ev==='dragover'); }));
window.addEventListener('drop',async(e)=>{ const f=e.dataTransfer.files[0]; if(f){ inputEl.value=await f.text(); runCompress(); toast('Loaded '+f.name); } });
document.querySelectorAll('[data-sample]').forEach(b=>b.addEventListener('click',()=>{ inputEl.value=SAMPLES[b.dataset.sample]; runCompress(); toast('Sample loaded'); }));

/* init with a sample so the tool is alive on load */
inputEl.value=SAMPLES.prose;
refreshModeInfo(); runCompress();
