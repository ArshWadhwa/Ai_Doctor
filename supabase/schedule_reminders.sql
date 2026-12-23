-- Run separately after deployment with Supabase Cron and pg_net enabled.
-- In Vault, save medly_tick_url (full HTTPS URL ending in /tick) and
-- medly_tick_secret (same value as TICK_SECRET in the backend).
do $$
begin
  if not exists(select from vault.decrypted_secrets where name='medly_tick_url'
                and decrypted_secret like 'https://%/tick')
     or not exists(select from vault.decrypted_secrets where name='medly_tick_secret'
                   and length(decrypted_secret)>0) then
    raise exception 'Configure medly_tick_url and medly_tick_secret in Vault first';
  end if;
end $$;

select cron.schedule('medly-reminders', '* * * * *', $job$
  select net.http_post(
    url := (select decrypted_secret from vault.decrypted_secrets where name='medly_tick_url'),
    headers := jsonb_build_object('Content-Type', 'application/json', 'X-Tick-Secret',
      (select decrypted_secret from vault.decrypted_secrets where name='medly_tick_secret')),
    body := '{}'::jsonb,
    timeout_milliseconds := 55000
  );
$job$);

select cron.schedule('medly-expire-drafts', '15 * * * *', $job$
  delete from public.reminders where status='paused' and confirm_by < now() - interval '1 day';
$job$);
