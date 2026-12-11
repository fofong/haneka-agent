<div dir="rtl">

# Haneka ایجنٹ (Haneka agent)

[English](README.md) · [中文](README.zh-CN.md) · [Español](README.es.md) · اردو

**[Hermes Agent](https://github.com/NousResearch/hermes-agent) (نوس ریسرچ) کی ایک تقسیم (distribution) جو طویل عرصے تک بغیر رکے چلنے والے ایجنٹس کی اعتبار (reliability) پر مرکوز ہے۔**

Haneka اپ سٹریم (upstream) کے بنیادی رویے کو نہیں بدلتا، بلکہ صرف اضافی (additive) صلاحیتیں اوپر چڑھاتا ہے — نئی ٹیبلز، نئی کنفگ کلیدیں، نئے اینڈ پوائنٹس — اپ سٹریم کی سیمانٹکس کو کبھی دوبارہ تشریح نہیں کیا جاتا۔ خلاصہ ایک جملے میں: _دنوں تک بغیر خرابی چلے؛ اگر خراب ہو جائے تو بغیر ضمنی اثرات دہرائے بحال ہو جائے۔_

| صلاحیت                 | ماڈیول                                               | کیا دیتا ہے                                                                                                                                                                             |
| ---------------------- | ---------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ایفیکٹ لیجر            | `agent/effect_ledger.py`                             | ٹول کی سطح پر مستقل اثرات کا ریکارڈ: انجام شدہ بیرونی ضمنی اثرات قابل استفسار اور idempotent طور پر قابلِ اعادہ ہیں — بحالی میں کبھی دو بار چارج یا ارسال نہیں ہوتا                     |
| اسٹیپ رائٹس            | `hermes_state_step_writes.py`                        | ٹاسک کی سطح پر رائٹ idempotency (اضافی ٹیبل): کریش کے بعد بحال شدہ منطقی رائٹ کبھی دو بار محفوظ نہیں ہوتا                                                                               |
| کرون جوب لیز           | `cron/job_lease.py`                                  | اضافی `job_leases` ٹیبل + `lease_fence` اسٹیمپ: چھوٹی ہوئی cron رنز لیز ہولڈر بحال کرتا ہے، دو بار چلنے سے بچتا ہے                                                                      |
| ریزوم پالیسی           | `cron/resume_policy.py`، `agent/resume_compat.py`    | چھوٹی ہوئی رنز کے لیے `resume_hint` کلاسی فائر؛ receipt کی provenance بدلنے والی ریزومز مسترد کر دی جاتی ہیں                                                                            |
| رِپلے ریٹینشن          | `agent/replay_cleanup.py` + کنفگ                     | رِپلے آرکائیو کی اختیاری ریٹینشن؛ post-compaction کلین اپ ہک کی مثال [`docs/hooks/`](docs/hooks/README.md) میں؛ ختم شدہ سیشنز محفوظ رکھے جاتے ہیں، آرکائیو شدہ تاریخ کبھی صاف نہیں ہوتی |
| ایفیکٹ لیجر آبزرویبلٹی | `hermes_cli/web_routers/effect_ledger.py` + ڈیسک ٹاپ | صرف-پڑھ اعداد و شمار کا اینڈ پوائنٹ اور صرف-پڑھ ڈیسک ٹاپ کارڈ                                                                                                                           |

باقی سب اپ سٹریم Haneka Agent ہے، جوں کا توں: سیکھنے کا لوپ (تجربات سے skills کی تخلیق، استعمال کے دوران بہتری، FTS5 سیشن سرچ)، مستقل میموری اور صارف ماڈلنگ، میسجنگ گیٹ وے (ٹیلی گرام، ڈسکارڈ، سلیک، واٹس ایپ، سگنل، ای میل) کے ساتھ مکمل ٹرمینل UI، بلٹ ان cron شیڈیولنگ، الگ ذیلی ایجنٹس اور RPC ٹول سکرپٹس، اور کسی بھی پرووائیڈر کے ساتھ ماڈل روٹنگ۔

## انسٹالیشن (Installation)

Haneka اسی ریپوزٹری سے انسٹال ہوتا ہے۔ (اپ سٹریم کا one-liner اپ سٹریم Haneka Agent انسٹال کرتا ہے، Haneka نہیں۔)

<div dir="ltr">

```bash
# اس ریپوزٹری کو clone کریں، پھر:
git checkout v0.4.2   # Haneka کا پہلا ریلیز، اپ سٹریم v0.23.1 پر مبنی
uv sync --group dev           # uv درکار ہے؛ Python 3.11–3.14
```

</div>

CLI کا انٹری پوائنٹ اپ سٹریم کا کمانڈ نام `hermes` برقرار رکھتا ہے (اندرونی شناخت کنندہ، تبدیل نہیں ہوا):

<div dir="ltr">

```bash
hermes              # انٹرایکٹو CLI — بات چیت شروع کریں
hermes model        # اپنا LLM پرووائیڈر اور ماڈل منتخب کریں
hermes tools        # کنفیگر کریں کہ کون سے ٹولز ایکٹو ہیں
hermes gateway      # میسجنگ گیٹ وے شروع کریں (ٹیلی گرام، ڈسکارڈ، وغیرہ)
hermes desktop      # ڈیسک ٹاپ ایپ بنائیں اور چلائیں (Haneka variant)
hermes setup        # مکمل سیٹ اپ وزرڈ
hermes doctor       # کسی بھی مسئلے کی تشخیص کریں
```

</div>

## ورژن اور اپ سٹریم ہم آہنگی

Haneka اپ سٹریم کے git-tag ورژننگ طریقہ کار کو برقرار رکھتا ہے، نیا طریقہ ایجاد نہیں کرتا۔ Haneka ریلیزز `v0.4.N` ٹیگ کے ساتھ نشان زد ہوتی ہیں (`desktop` snapshot برانچ سے کٹے ہوئے)۔ اپ سٹریم سے فی-بیچ فرق، بلڈ/ٹیسٹ کمانڈز، اور معلوم pre-existing (غیر-Haneka) ٹیسٹ ناکامیاں [HANEKA.md](HANEKA.md) میں دستاویزی ہیں۔

## دستاویزات (Documentation)

- [HANEKA.md](HANEKA.md) — Haneka کیا شامل کرتا ہے، اپ سٹریم سے فی-بیچ فرق، ورژننگ، ٹیسٹ کی صورتحال
- [docs/hooks/](docs/hooks/README.md) — تقسیم کے ساتھ آنے والے نمونہ shell hooks
- [CONTRIBUTING.md](CONTRIBUTING.md) — ڈیویلپمنٹ سیٹ اپ اور تعاون کی گائیڈ (اپ سٹریم گائیڈ؛ مشترکہ کور پر لاگو)
- [SECURITY.md](SECURITY.md) — اعتماد کا ماڈل اور کمزوریوں کی رپورٹنگ
- اپ سٹریم حوالہ جاتی دستاویزات: [hermes-agent.nousresearch.com/docs](https://hermes-agent.nousresearch.com/docs/) — بنیادی رویہ تبدیل نہیں ہوا، اس لیے اپ سٹریم دستاویزات یوں لاگو ہوتی ہیں

## OpenClaw، Claude Code، Codex CLI یا Cursor سے منتقلی

`hermes setup` ان ایجنٹس سے آپ کی سیٹنگز، یادیں اور مہارتیں امپورٹ کر سکتا ہے (OpenClaw سے، آپ کے کہنے پر API کیز بھی)۔ انسٹالیشن کے بعد کسی بھی وقت:

<div dir="ltr">

```bash
hermes plugins install agent-importers          # فی پروفائل ایک بار
hermes import-agent openclaw                    # انٹرایکٹو مائیگریشن (مکمل پری سیٹ)
hermes import-agent openclaw --dry-run          # جائزہ لیں کہ کیا مائیگریٹ ہوگا
hermes import-agent openclaw --migrate-secrets  # اجازت یافتہ API کیز بھی
hermes import-agent claude-code                 # یا codex / cursor
```

</div>

## تعاون (Contributing)

تعاون خوش آمدید — ڈیویلپمنٹ سیٹ اپ، کوڈ اسٹائل اور PR کے طریقہ کار کے لیے [CONTRIBUTING.md](CONTRIBUTING.md) دیکھیں۔ Haneka کے مخصوص ڈیزائن نوٹس [HANEKA.md](HANEKA.md) میں ہیں۔

## لائسنس (License)

MIT — تفصیلات کے لیے [LICENSE](LICENSE) دیکھیں (Copyright (c) 2025 Nous Research)۔

MIT لائسنس یافتہ [Hermes project](https://github.com/NousResearch/hermes-agent) (Nous Research) کی بنیاد پر تعمیر کردہ۔

</div>
