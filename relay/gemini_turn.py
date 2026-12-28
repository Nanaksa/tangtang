"""One complete turn. Both transports must use the same configured Gemini model."""
import asyncio
import time

PHONE_MODEL = 'gemini-4-hydrogen'
DAILY_PHONE = 'gemini-3.8-flash'


def phone_backup_first(app):
    # The phone agent serializes requests. Keep only two timestamps and no
    # content. Spend the bypass once, even on a cancelled or failed rescue.
    until = getattr(app, '_phone_skip_until', 0.)
    if type(until) is not float or not until:
        return False
    app._phone_skip_until = 0.
    return time.monotonic() < until


def phone_result(app, rescued=False):
    # Only a validated same-model rescue counts. After two consecutive
    # transient link failures, skip one slow primary on a nearby next turn.
    before = getattr(app, '_phone_rescue_at', None)
    now = time.monotonic()
    repeated = rescued and type(before) is float and 0 <= now-before <= 45
    app._phone_skip_until = now+20 if repeated else 0.
    app._phone_rescue_at = now if rescued and not repeated else None


def transient(code):
    return code in ('timeout','connect_timeout','connect','proxy','http_408',
                    'http_425','http_429','http_500','http_502','http_503','http_504')


class GeminiTimeout(RuntimeError):
    """Report the final transport deadline without forwarding provider details."""


class Rejected(RuntimeError):
    """Do not retry a refusal on another transport."""


def model_name(app):
    primary = getattr(app, 'google_gemini_section', {})
    return primary.get('model') or getattr(app, 'gemini_section', {}).get('model')


def matching_backup(app):
    section = getattr(app, 'gemini_section', {})
    model = model_name(app)
    return bool(model and model.startswith('gemini-') and section.get('enabled', True)
                and section.get('model') == model)


def primary_budget(remaining, *, backup=True):
    # Reserve 44% even when an upstream planner has used part of the deadline.
    return max(.001, remaining * (.56 if backup else 1.0))


def checked(result, validate, model, provider):
    raw, meta = result
    finish = str(meta.get('finish_reason') or '').lower()
    if finish in ('content_filter', 'safety', 'refusal', 'blocklist', 'prohibited_content',
                  'recitation', 'spii', 'image_safety'):
        raise Rejected('Gemini declined')
    if meta.get('finish_reason') not in (None, 'stop', 'STOP'):
        raise ValueError('incomplete Gemini reply')
    answer = validate(raw)
    if not answer:
        raise ValueError('empty Gemini reply')
    return answer, dict(meta, provider=provider, model=model, rerouted=provider != 'google_ai')


async def backup_result(request, deadline, redial):
    # Only the HTTP layer can certify that neither provider saw a request.
    # Reuse the original deadline, leaving time for both connection and reply.
    loop = asyncio.get_running_loop()
    try:
        return await asyncio.wait_for(request, deadline - loop.time()), 'aihubmix'
    except TimeoutError as exc:
        if redial is None or not getattr(exc, 'qq_unsent', False) or deadline - loop.time() < 3.:
            raise
    async with asyncio.timeout_at(deadline):
        return await redial(), 'google_ai'


async def generate(app, system, prompt, validate, *, primary=9.0, total=13.0, on_text=None,
                   phone=False, background=False, private_draft=False):
    # The phone agent allows 14s, including the local memory and validation work.
    # A failed connection should leave the entire unused time for the second transport.
    loop = asyncio.get_running_loop()
    start = loop.time()
    deadline = start + total
    model = model_name(app)
    if not model or not model.startswith('gemini-'):
        raise RuntimeError('Gemini model unavailable')
    if phone and model != PHONE_MODEL:
        raise RuntimeError('Gemini phone model unavailable')
    redial = None
    rescued = False
    skip = phone and matching_backup(app) and phone_backup_first(app)
    # Only explicitly marked QQ text drafts can share the regular chat region state.
    # All phone requests keep their independent decision and timeout.
    background_chat = None
    status = None
    if (private_draft and background and not phone and on_text is None and matching_backup(app)
            and getattr(app.upstream, 'qq_independent', False) is True
            and not getattr(app.upstream, 'phone_session', False)):
        import tang_trio
        background_chat = tang_trio.chat_health(app.upstream)
        if background_chat is not None:
            skip = background_chat.region_until > time.monotonic()
    if app.google_gemini_enabled and not skip:
        accepted = False
        def preview(text):
            nonlocal accepted
            if not accepted:
                accepted = bool(on_text(text))
            return accepted
        options = {'single_attempt': True}
        if background_chat is not None:
            def headers(code):
                nonlocal status
                status = code
            options['qq_response'] = headers
        if on_text is not None:
            options['on_text'] = preview
        budget = min(primary, primary_budget(total)) if matching_backup(app) else total
        dispatched = None
        try:
            async with asyncio.timeout(budget) as timer:
                if background and not phone and on_text is None and total > budget:
                    # Compensate actual setup time only. At 15/28 seconds at
                    # least 11.05 seconds remain for the same-model backup.
                    def sent():
                        nonlocal dispatched
                        if dispatched is not None or timer.expired():return
                        dispatched = loop.time()
                        timer.reschedule(min(dispatched + budget, deadline - .85 * (total - budget)))
                    options['on_dispatch'] = sent
                result = await app.upstream.gemini_native('google_gemini', system, prompt, **options)
            value = checked(result, validate, model, 'google_ai')
            if phone: phone_result(app)
            return value
        except Exception as exc:
            # Never log prompts, generated text or raw provider errors.
            if getattr(app, 'logger', None):
                if background:
                    app.logger.warning('Gemini primary failed (%s) draft dispatch_ms=%s elapsed_ms=%d',
                                       type(exc).__name__, None if dispatched is None else round((dispatched-start)*1000),
                                       round((loop.time()-start)*1000))
                else:
                    app.logger.warning('Gemini primary failed (%s)', type(exc).__name__)
            if background and getattr(exc, 'qq_unsent', False):
                def redial():
                    return app.upstream.gemini_native('google_gemini', system, prompt, single_attempt=True,
                                                      qq_backup=True, redial=True)
            import tang_trio
            rescued = phone and transient(tang_trio.error_code(exc))
            if accepted and isinstance(exc, asyncio.TimeoutError):
                raise GeminiTimeout('Gemini deadline') from None
            region = background_chat is not None and isinstance(exc, tang_trio.RegionUnavailable)
            denied = status is not None and status not in (200, 408, 425, 429, 500, 502, 503, 504)
            if (accepted or isinstance(exc, (tang_trio.Blocked, Rejected))
                    or (on_text is not None and isinstance(exc, ValueError))
                    or (not region and (denied or not tang_trio.retryable(app, exc)))):
                raise RuntimeError('Gemini turn unavailable') from None
    if not matching_backup(app):
        raise RuntimeError('no matching Gemini backup')
    section = app.gemini_section
    payload = {key: section[key] for key in ('temperature', 'top_p', 'max_tokens',
               'thinking_level', 'reasoning_effort', 'safety_settings') if key in section}
    payload.update(model=model, stream=True, messages=[
        {'role': 'system', 'content': system}, {'role': 'user', 'content': prompt}])
    try:
        request = app.upstream.stream_chat('gemini', payload, single_attempt=True)
        result, provider = await backup_result(request, deadline, redial)
        value = checked(result, validate, model, provider)
        if phone: phone_result(app, rescued)
        return value
    except asyncio.TimeoutError:
        raise GeminiTimeout('Gemini deadline') from None
    except Exception:
        raise RuntimeError('Gemini turn unavailable') from None
