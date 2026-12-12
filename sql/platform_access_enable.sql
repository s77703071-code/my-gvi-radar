begin;
grant usage on schema gvi_platform_access_private to authenticated;
grant execute on function gvi_platform_access_private.read_access(),gvi_platform_access_private.read_audit(),
    gvi_platform_access_private.change_access(uuid,text,text,uuid,uuid,boolean,text),
    public.gvi_platform_module_access(),public.gvi_platform_access_audit(),
    public.gvi_platform_change_access(uuid,text,text,uuid,uuid,boolean,text) to authenticated;
commit;
