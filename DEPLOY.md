# النشر الدائم على Render (مجاني)

الملفات جاهزة: `Dockerfile` و`render.yaml`. اللي فاضل حسابات.

## اللي محتاجينه
1. حساب GitHub مجاني (يتخزن عليه الكود) — بإيميل راضي، من غير كارت.
2. حساب Render مجاني (بيشغّل الموقع) — بإيميل راضي، من غير كارت.

## الخطوات (5 دقايق)

### أ) الكود على GitHub
```
cd video-downloader
git init
git add .
git commit -m "video downloader"
git branch -M main
git remote add origin https://github.com/<USER>/video-downloader.git
git push -u origin main
```
(الريبو يتعمل Private، ومش محتاج أي ملف سري جواه)

### ب) Render
1. render.com → New → **Web Service**
2. اربط الريبو `video-downloader`
3. Render بيلاقي `Dockerfile` لوحده → Instance Type: **Free**
4. Environment:
   - `MAX_CONCURRENT` = `1`
   - `ACCESS_PIN` = الكود اللي هيقوله لراضي (4 أرقام)
5. Create Web Service → البيلد بياخد ~4 دقايق
6. اللينك بيطلع زي: `https://video-downloader-xxxx.onrender.com`

## بعد النشر: اختبار القبول (لازم قبل ما يتبعت)
- افتح اللينك → اكتب الكود → الصفحة تفتح
- جرب تيك توك (أسرع حاجة) → لازم ملف mp4 ينزل فعلاً
- جرب إنستجرام ريلز
- لو الاتنين نزلوا، اللينك جاهز يتبعت

## ملاحظات تشغيل
- **الخطة المجانية 512 ميجا رام** وبتنام بعد 15 دقيقة سكون؛ أول فتح بعد النوم بياخد ~دقيقة
  (Render بيعرض صفحة تحميل). عشان كده `MAX_CONCURRENT=1`.
- لو ظهرت أخطاء نفاد ذاكرة على فيديوهات كبيرة، ضيف متغير `MAX_HEIGHT=720`.
- **الملفات مؤقتة**: التحميل بيتبعت للمتصفح على طول، فمفيش داعي لتخزين دائم.
- **كوكيز**: لو عايز فيسبوك/إنستجرام اللي بيطلبوا تسجيل دخول، ارفع `cookies.txt`
  في Render كـ **Secret File** على المسار `/app/cookies.txt`. من غير موافقة راضي، منعملش ده.

## بدائل لو Render ما نفعش
- أي استضافة بتشغّل Docker (Koyeb / Fly / Railway) — كلها بتطلب كارت، فمستبعدة.
- Hugging Face Spaces: الـ Docker Spaces بقت مدفوعة (PRO)، فمش خيار.
- Cloudflare (حسابه الحالي): مش بيشغّل yt-dlp ولا ffmpeg، مستحيل.
