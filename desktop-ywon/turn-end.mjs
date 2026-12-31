// When the phrase is over. A fixed pause is a compromise: a complete question waits for nothing, and a person who thinks
// after "and" gets cut off. So the words decide. `command` is the rule of the original project for commands of the computer.
const RU_OPEN=/(?:^|\s)(?:и|а|но|или|либо|что|чтобы|если|когда|потому|поэтому|также|то|как|где|который|которая|которые|в|во|на|с|со|к|ко|у|о|об|от|до|из|за|по|под|над|при|про|для|без|через|между|не|ни|мне|мой|моя|мою|этот|эту|эта|ещё|еще|ну|вот|э+|эм+|м+|короче|типа|значит|допустим|например|пожалуйста найди|я|ты|он|она|мы|вы|они|хочу|надо|нужно|запомни|напомни|напиши|скажи|спроси)$/i;
const EN_OPEN=/(?:^|\s)(?:and|or|but|so|because|that|if|when|where|which|who|the|a|an|to|of|in|on|at|for|with|from|by|about|as|than|my|your|this|is|are|was|not|please|um+|uh+|er+|like|well|say|tell|ask|remind|write)$/i;
const SHORT=/^(?:да|нет|ага|угу|ок|окей|хорошо|ладно|спасибо|стоп|хватит|тихо|замолчи|помолчи|отмена|отмени|дальше|продолжай|продолжи|разрешаю|привет|yes|no|ok|okay|thanks|thank you|stop|quiet|cancel|next|continue|hi|hello)[.!?]?$/i;
const COUNCIL=/^(?:пожалуйста\s+)?(?:открой|покажи|закрой|включи|выключи|останови|запусти|поставь|сверни|разверни|спрячься|скройся|очисти|переключи|open|show|close|turn|stop|start|hide|switch)\s/i;
const QUESTION=/^(?:а\s+|и\s+|ну\s+)?(?:кто|что|где|когда|куда|откуда|почему|зачем|как|какой|какая|какое|какие|сколько|чей|можешь|можно|есть ли|what|who|where|when|why|how|which|whose|can|could|do|does|did|is|are|will)(?=\s)/i;

/** Milliseconds of silence that end this phrase. null: the pause from the settings. */
export function quickPause(text,command=()=>null){
  const line=text.trim(),bare=line.replace(/[.!?…]+$/,'').trim(),words=bare.split(/\s+/).length;
  if(!bare||line.length>300||/[,:;–—-]$|…$|\.\.\.$/.test(line))return null;
  if(SHORT.test(line))return 600;
  if(RU_OPEN.test(bare)||EN_OPEN.test(bare))return null;
  const known=command(line);
  if(known!==null)return known;
  if(words<2)return null;
  if(COUNCIL.test(bare)&&words<=7)return 850;
  if((QUESTION.test(bare)||line.endsWith('?'))&&words>=2)return 850;
  return words>=4&&words<=8?1100:null; // a long story has long pauses inside
}
