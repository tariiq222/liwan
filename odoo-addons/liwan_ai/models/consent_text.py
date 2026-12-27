# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The AI acknowledgement and liability disclaimer a tenant signs before any AI run, on any provider (spec 2026-11-04 §6.8).

A new wording gets a new ``CONSENT_VERSION``; every consent signed for an older version stops counting at once
(spec 2026-11-04 §6.8). The signer's client echoes the version and ``CONSENT_TEXT_HASH``, proving it showed this
exact text. The wording is a draft until a legal specialist approves it (spec §10).
"""
import hashlib

CONSENT_VERSION = '2026-12-25-draft-3'

CONSENT_TEXT_AR = """مسودة بانتظار المراجعة القانونية.

إقرار استخدام الذكاء الاصطناعي وإخلاء المسؤولية

أولًا: الأطراف والأدوار
المنشأة الموقِّعة هي جهة التحكم في بياناتها. وليوان جهة معالجة تشغّل المساعد نيابة عنها. ومزوّد نموذج الذكاء الاصطناعي معالج فرعي: تختاره المنشأة إذا استخدمت مفتاحها الخاص، أو يختاره مشغّل ليوان إذا استخدمت المنشأة مزوّد المنصة.

ثانيًا: ما يُرسل وسببه
يُرسل إلى المزوّد نص المحادثة، ونتائج الأدوات التي يحتاجها المساعد ليجيب عن سؤال المستخدم، وذلك فقط ضمن ما يملك المستخدم صلاحية رؤيته في ليوان. والغرض الوحيد هو إجابة المستخدم وتنفيذ ما يطلبه بموافقته.

ثالثًا: ما يمنع الخادم إرساله
التزامًا بنظام حماية البيانات الشخصية ولوائحه الصادرة عن الهيئة السعودية للبيانات والذكاء الاصطناعي، يطبّق خادم ليوان منعًا تقنيًا، مع أي مزوّد وأي مفتاح، على ما يلي:
- البيانات الشخصية الحساسة: الصحية ومنها الصحة النفسية والعلاج والخدمات الصحية، والحيوية كالبصمة وصورة الوجه، والوراثية، والائتمانية، والمعتقد الديني أو الفكري أو السياسي، والأصل العرقي أو القبلي، والبيانات الأمنية والجنائية، وما يدل على عدم معرفة الأبوين أو أحدهما.
- رقم الهوية الوطنية والإقامة والجواز، ووثائق الهوية الرسمية وصورها.
- رقم الآيبان والحسابات البنكية والبطاقات البنكية.
- الراتب والبدلات والتعويضات المحفوظة لكل شخص.
ويعمل المنع على ثلاث خطوات:
- الحقول والأقسام: لا تُقبل أي أداة تعرض حقلًا من هذه الحقول، ولا تُتاح للمساعد أقسام الرواتب والإنذارات والتأمين الطبي.
- الجمل: يفحص الخادم كل نص قبل خروجه، وإذا وجد في جملة كلمة من قائمة محددة تدل على بيانات حساسة حجب الجملة كلها.
- الأرقام والعناوين: يحجب الخادم بعد ذلك أرقام الهوية والإقامة والآيبان والبطاقات البنكية المكتوبة بصيغها المعروفة، ويضع مكان أرقام الهاتف والبريد الإلكتروني رموزًا لا يستطيع المزوّد قراءتها.
وتمر سجلات المنشأة التي تُفهرس ليبحث فيها المساعد بالفحص نفسه، وتُحجب منها أرقام الهاتف والبريد الإلكتروني، ولا تُرسل الصور ولا العناوين المخفية خلف كلمات الروابط. أما الرابط المكتوب في النص نفسه فيُرسل كأي نص آخر.
ولهذا المنع حدود: تُرسل أسماء الأشخاص ومسمياتهم الوظيفية ونصوص العمل العادية. ويتعرّف فحص الجمل على كلمات قائمته فقط، فقد تمر معلومة حساسة كُتبت بعبارة غير متوقعة أو بخطأ إملائي أو بلغة أخرى، وقد يمر رقم جواز أو راتب كُتب داخل نص. ولا يشمل فحص الجمل المحادثات المحفوظة قبل تطبيقه. وقد يحجب الفحص أحيانًا جملة عادية أو رقمًا عاديًا يشبه رقم هوية.

رابعًا: الحمايات الأخرى
لكل منشأة قاعدة بيانات مستقلة، ولا يتصل خادم الذكاء إلا بالجهات المسموح بها، ويُسجَّل كل إجراء ينفذه المساعد، وتُحذف المحادثات وفق مدة الاحتفاظ المحددة في الإعدادات.

خامسًا: التزامات المنشأة
تقرّ المنشأة بأن لديها مسوّغًا نظاميًا لمعالجة البيانات بهذه الطريقة، وأنها تُبلغ موظفيها وعملاءها بذلك في سياسة الخصوصية لديها، وأنها توجّه مستخدميها إلى عدم كتابة بيانات صحية أو أرقام هوية أو غيرها من البيانات الحساسة بأيديهم داخل المحادثة؛ فالنص الحر لا يمكن ضمان اكتشاف كل ما فيه.

سادسًا: حدود المسؤولية
لا تتحمل ليوان مسؤولية معالجة المزوّد لما يصله من بيانات، ولا مسؤولية ما يكتبه مستخدمو المنشأة بأنفسهم داخل المحادثة، ولا مسؤولية اختيار المنشأة لمزوّدها وشروطه إذا استخدمت مفتاحها الخاص. ولا يعفي هذا الإقرار أي طرف من التزاماته النظامية.

سابعًا: السريان والسحب
يسري هذا الإقرار على المنشأة كلها، ولا يعمل المساعد قبل توقيعه. ويمكن سحبه في أي وقت من إعدادات الذكاء الاصطناعي، فيتوقف المساعد فورًا. وأي نسخة جديدة من هذا النص تتطلب توقيعًا جديدًا."""

CONSENT_TEXT_EN = """Draft pending legal review.

AI use acknowledgement and liability disclaimer

1. Parties and roles
The signing organization is the controller of its data. LiwanOS is a processor that runs the assistant on its behalf. The AI model provider is a sub-processor, chosen by the organization when it uses its own key, or by the LiwanOS operator when the organization uses the platform provider.

2. What is sent and why
The provider receives the conversation text and the tool results the assistant needs to answer the user, limited to what that user may see in LiwanOS. The only purpose is to answer the user and to carry out what the user asks, with the user's approval.

3. What the server blocks
To comply with the Personal Data Protection Law and the regulations of the Saudi Data and AI Authority, the LiwanOS server technically blocks the following, for every provider and every key:
- sensitive personal data: health (including mental health, treatment and health services), biometric (such as fingerprints and face images), genetic, credit, religious, intellectual or political belief, ethnic or tribal origin, security and criminal data, and data revealing that one or both parents are unknown;
- national ID, iqama and passport numbers, and official identity documents and their copies;
- IBANs, bank accounts and payment cards;
- each person's stored salary, allowances and compensation.
The block works in three steps:
- fields and sections: no tool that exposes one of these fields is accepted, and the payroll, warnings and medical insurance sections are not available to the assistant;
- sentences: the server scans every text before it leaves, and when a sentence contains a word from a fixed list that points to sensitive data, it withholds the whole sentence;
- numbers and addresses: the server then withholds identity and iqama numbers, IBANs and payment card numbers written in their known forms, and puts codes the provider cannot read in place of phone numbers and email addresses.
The organization's records that are indexed for the assistant to search pass the same scan; phone numbers and email addresses are withheld from them, and images and the addresses behind linked words are not sent. A link address written in the text itself is sent like any other text.
This block has limits. People's names, job titles and ordinary business text are sent. The sentence scan knows only the words on its list, so a sensitive fact in an unexpected wording, with a misspelling or in another language can pass, and so can a passport number or a salary written inside a text. The sentence scan does not cover conversations saved before it applied. The scan may sometimes withhold an ordinary sentence, or an ordinary number that looks like an identity number.

4. Other safeguards
Each organization has its own database, the AI server connects only to allowed hosts, every action the assistant takes is recorded, and conversations are deleted after the retention period set in the settings.

5. The organization's duties
The organization confirms that it has a lawful basis for this processing, that it informs its employees and customers in its privacy notice, and that it instructs its users not to type health data, identity numbers or other sensitive data into the conversation themselves; free text a user types cannot be guaranteed to be fully detected.

6. Limits of liability
LiwanOS is not liable for the provider's processing of the data it receives, for what the organization's users type into the conversation themselves, or for the organization's choice of provider and its terms when it uses its own key. This acknowledgement does not release any party from its legal obligations.

7. Effect and revocation
This acknowledgement applies to the whole organization, and the assistant does not run before it is signed. It can be revoked at any time from the AI settings, which stops the assistant at once. Any new version of this text requires a new signature."""

CONSENT_TEXT_HASH = hashlib.sha256(f'{CONSENT_TEXT_AR}\n{CONSENT_TEXT_EN}'.encode()).hexdigest()
