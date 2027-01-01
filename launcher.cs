using System;
using System.Diagnostics;
using System.Text;

class Launcher
{
    static string Quote(string a)
    {
        if (a == null) return "\"\"";
        if (a.Length == 0) return "\"\"";
        bool need = false;
        foreach (char c in a)
        {
            if (char.IsWhiteSpace(c) || c == '"') { need = true; break; }
        }
        if (!need) return a;
        StringBuilder sb = new StringBuilder();
        sb.Append('"');
        int bs = 0;
        foreach (char c in a)
        {
            if (c == '\\') { bs++; continue; }
            if (c == '"')
            {
                sb.Append('\\', bs * 2 + 1);
                sb.Append('"');
                bs = 0;
                continue;
            }
            if (bs > 0) { sb.Append('\\', bs); bs = 0; }
            sb.Append(c);
        }
        sb.Append('\\', bs * 2);
        sb.Append('"');
        return sb.ToString();
    }

    static int Main(string[] args)
    {
        string python = @"D:\tools\Anaconda\python.exe";
        string script = @"D:\homework\shixun\agent\main.py";
        StringBuilder cmd = new StringBuilder();
        cmd.Append("-X utf8 ");
        cmd.Append(Quote(script));
        foreach (string a in args)
        {
            cmd.Append(' ');
            cmd.Append(Quote(a));
        }
        ProcessStartInfo psi = new ProcessStartInfo();
        psi.FileName = python;
        psi.Arguments = cmd.ToString();
        psi.UseShellExecute = false;
        try
        {
            Process p = Process.Start(psi);
            p.WaitForExit();
            return p.ExitCode;
        }
        catch (Exception e)
        {
            Console.Error.WriteLine("launcher error: " + e.Message);
            return 1;
        }
    }
}
