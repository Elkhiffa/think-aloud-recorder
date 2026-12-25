'use strict';
/* 跑测直出：录完一场就能复制的一条指令，外部 agent 等转写完成后接着整理、导出到草稿表，全程不问人。主窗口「上一场」和场次库详情共用。 */
(function(){
  function instruction(s,{vault,appDir}){
    const status=appDir?`"${appDir}\\runtime\\python.exe" -B -X utf8 "${appDir}\\agent_cli.py" transcription-status "${s.path}"`:`agent_cli.py transcription-status "${s.path}"`;
    return ['请用 Think Aloud 把这一场跑测从整理做到导出成草稿表。这件事整个交给你：全程不要停下来问我，做完一次性汇报。',
      '场次编号：'+s.id,'场次文件夹：'+s.path,'资料库：'+vault,...(appDir?['软件目录（agent_cli.py 和 runtime 在这里）：'+appDir]:[]),
      '1. 等转写完成：在软件目录运行 '+status+'。state 为 recording 或 pending 是还在录制收尾或转写，隔 5 分钟再查；为 ready 往下做。为 failed 或 no_narration 时转写不会自己完成，不整理也不导出，直接汇报；为 not_started 隔 5 分钟再查一次，仍是 not_started 也直接汇报（多半要我在软件里点开始转写）。等了 3 小时还没 ready 就停下汇报。',
      '2. 整理：用单场整理方法（think-aloud-judgments）整理这一场并提交，按单场整理交接文件验收。只整理这一场；不改议题表、对应表、界面目录、标签和反馈文件。transcription-status 里 preprocessing 已是 complete 的，不重做，直接导出。',
      '3. 导出：提交后用导出方法（think-aloud-export）把这一场的问题导出成一张草稿表，用内置格式，新建在我的云空间，不读也不改任何别人的表。',
      '4. 需要我定的事（拿不准的判断、要我定的格子等）不要问我：按最稳妥的做法先做或留空，记下来。哪一步做不了，记下原因，继续做后面能做的。',
      '最后一次性告诉我：转写等了多久；整理的实例数、提议的新界面和拿不准的地方；新表链接、导出了几行、哪些格子要我定；没做成的步骤和原因。'].join('\n');
  }
  globalThis.ThinkAloudDirect={instruction};
})();
