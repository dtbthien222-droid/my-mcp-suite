using System.Runtime.InteropServices;

namespace CsiMcp;

/// <summary>
/// Registers a COM IOleMessageFilter on the STA thread so transient
/// RPC_E_CALL_REJECTED / SERVERCALL_RETRYLATER responses from busy ETABS/SAFE
/// UI threads automatically retry with backoff instead of failing tool calls.
/// </summary>
internal sealed class ComMessageFilter : IOleMessageFilter
{
    private const int ServerCallIsHandled = 0;
    private const int ServerCallRetryLater = 2;
    private const int PendingMsgWaitDefProcess = 2;

    [DllImport("Ole32.dll")]
    private static extern int CoRegisterMessageFilter(
        IOleMessageFilter? newFilter,
        out IOleMessageFilter? oldFilter);

    public static void Register()
    {
        if (Thread.CurrentThread.GetApartmentState() != ApartmentState.STA)
            return;
        try
        {
            _ = CoRegisterMessageFilter(new ComMessageFilter(), out _);
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"[csi-mcp] ComMessageFilter.Register skipped: {ex.Message}");
        }
    }

    public static void Revoke()
    {
        if (Thread.CurrentThread.GetApartmentState() != ApartmentState.STA)
            return;
        try
        {
            _ = CoRegisterMessageFilter(null, out _);
        }
        catch
        {
            // Ignore shutdown revoke errors.
        }
    }

    int IOleMessageFilter.HandleInComingCall(int dwCallType, IntPtr hTaskCaller, int dwTickCount, IntPtr lpInterfaceInfo)
        => ServerCallIsHandled;

    int IOleMessageFilter.RetryRejectedCall(IntPtr hTaskCallee, int dwTickCount, int dwRejectType)
    {
        // Retry for up to 15 seconds while ETABS/SAFE finishes analysis or redraws.
        if (dwRejectType == ServerCallRetryLater && dwTickCount < 15_000)
            return 50;
        return -1;
    }

    int IOleMessageFilter.MessagePending(IntPtr hTaskCallee, int dwTickCount, int dwPendingType)
        => PendingMsgWaitDefProcess;
}

[ComImport, Guid("00000016-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
internal interface IOleMessageFilter
{
    [PreserveSig]
    int HandleInComingCall(int dwCallType, IntPtr hTaskCaller, int dwTickCount, IntPtr lpInterfaceInfo);

    [PreserveSig]
    int RetryRejectedCall(IntPtr hTaskCallee, int dwTickCount, int dwRejectType);

    [PreserveSig]
    int MessagePending(IntPtr hTaskCallee, int dwTickCount, int dwPendingType);
}
